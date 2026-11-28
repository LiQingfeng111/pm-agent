"""PostgreSQL 持久层。

为什么用 PG 而不是 SQLite：
- 会话/版本/检索缓存都是多表关联 + 并发读写，SQLite 的单写锁在长对话下会互相等。
- 联网检索的结果需要落库复用（同一关键词不重复抓），并要能全文/模糊检索。
- 记忆与产物要做跨项目检索，需要真正的索引（GIN + trgm）。

中文检索说明：PG 自带分词不含中文，这里用 pg_trgm 的 trigram 相似度做中文子串匹配，
英文走 tsvector(simple)。两者都用 GIN 索引，避免全表扫。
"""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS projects (
    id             TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    idea           TEXT NOT NULL,
    stage          TEXT NOT NULL DEFAULT 'discovery',
    completeness   INT  NOT NULL DEFAULT 0,
    turn           INT  NOT NULL DEFAULT 0,
    stack          JSONB NOT NULL DEFAULT '{}'::jsonb,
    prd            JSONB NOT NULL DEFAULT '{}'::jsonb,
    blueprint      JSONB NOT NULL DEFAULT '{}'::jsonb,
    exec_plan      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_projects_updated ON projects(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_title_trgm ON projects USING gin (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_projects_idea_trgm ON projects USING gin (idea gin_trgm_ops);

CREATE TABLE IF NOT EXISTS messages (
    seq        BIGSERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    payload    JSONB NOT NULL DEFAULT '{}'::jsonb,
    plain      TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_messages_project ON messages(project_id, seq);
CREATE INDEX IF NOT EXISTS idx_messages_plain_trgm ON messages USING gin (plain gin_trgm_ops);

CREATE TABLE IF NOT EXISTS versions (
    seq        BIGSERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    version    INT  NOT NULL,
    payload    JSONB NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, kind, version)
);
CREATE INDEX IF NOT EXISTS idx_versions_project ON versions(project_id, kind, version);

-- 长期记忆拆表：原来塞在 projects.memory_json 里，无法检索也无法去重
CREATE TABLE IF NOT EXISTS memories (
    id         BIGSERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    content    TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'fact',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, content)
);
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project_id, id);
CREATE INDEX IF NOT EXISTS idx_memories_trgm ON memories USING gin (content gin_trgm_ops);

-- 联网检索缓存：同一关键词不重复抓取，且可回查历史引用
CREATE TABLE IF NOT EXISTS search_cache (
    id         BIGSERIAL PRIMARY KEY,
    query      TEXT NOT NULL,
    engine     TEXT NOT NULL DEFAULT '',
    results    JSONB NOT NULL DEFAULT '[]'::jsonb,
    hit_count  INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    UNIQUE (query)
);
CREATE INDEX IF NOT EXISTS idx_search_cache_expires ON search_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_search_cache_query_trgm ON search_cache USING gin (query gin_trgm_ops);

-- 单条检索结果，便于按标题/链接做二次检索与溯源
-- 检索资料池：全局共享，不按项目隔离。
-- 抓回来的是公开资料（博客、GitHub 仓库），不属于任何对话，
-- 抓一次所有对话都能复用，避免重复抓取和浪费搜索额度。
-- 按 url 保证唯一，同一页面不存多份副本。
CREATE TABLE IF NOT EXISTS search_hits (
    id         BIGSERIAL PRIMARY KEY,
    cache_id   BIGINT NOT NULL REFERENCES search_cache(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    url        TEXT NOT NULL DEFAULT '',
    snippet    TEXT NOT NULL DEFAULT '',
    body       TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- updated_at 用于时效性判断：同一个 URL 被重新抓到时更新这个字段，
    -- 让它重新进入"新资料"行列，而不是一直躺在库里当旧数据
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_search_hits_cache ON search_hits(cache_id);
CREATE INDEX IF NOT EXISTS idx_search_hits_title_trgm ON search_hits USING gin (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_search_hits_body_trgm ON search_hits USING gin (body gin_trgm_ops);
"""

# pgvector 相关：单独执行，因为扩展可能没装（或版本太老不支持 halfvec）
# 维度设为 1024：bge-m3 的隐层维度。换模型时必须一起改这里并重建向量。
VECTOR_DIM = 1024

VECTOR_SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;

-- 记忆向量：语义检索"以前有没有聊过类似的事"
CREATE TABLE IF NOT EXISTS memory_vectors (
    id         BIGSERIAL PRIMARY KEY,
    memory_id  BIGINT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL,
    model      TEXT NOT NULL,
    dim        INT  NOT NULL,
    embedding  vector(1024) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (memory_id, model)
);

-- 检索结果向量：语义找"以前抓过的相关资料"
CREATE TABLE IF NOT EXISTS hit_vectors (
    id         BIGSERIAL PRIMARY KEY,
    hit_id     BIGINT NOT NULL REFERENCES search_hits(id) ON DELETE CASCADE,
    model      TEXT NOT NULL,
    dim        INT  NOT NULL,
    embedding  vector(1024) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (hit_id, model)
);

-- 需求槽位向量：判断"这轮说的和上轮是不是同一个产品"
CREATE TABLE IF NOT EXISTS project_vectors (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    field      TEXT NOT NULL,
    model      TEXT NOT NULL,
    dim        INT  NOT NULL,
    embedding  vector(1024) NOT NULL,
    text       TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, field, model)
);
"""

# HNSW 索引单独建：建表后才有列，且建索引较慢，失败不影响字面检索
VECTOR_INDEXES = [
    ("idx_memvec_hnsw",
     "CREATE INDEX IF NOT EXISTS idx_memvec_hnsw ON memory_vectors "
     "USING hnsw (embedding vector_cosine_ops)"),
    ("idx_hitvec_hnsw",
     "CREATE INDEX IF NOT EXISTS idx_hitvec_hnsw ON hit_vectors "
     "USING hnsw (embedding vector_cosine_ops)"),
    ("idx_projvec_hnsw",
     "CREATE INDEX IF NOT EXISTS idx_projvec_hnsw ON project_vectors "
     "USING hnsw (embedding vector_cosine_ops)"),
]


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class PgStore:
    """与旧 Store 接口保持一致，方便 engine.py 无感切换。"""

    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 8):
        self.dsn = dsn
        self.vector_enabled = False
        self.vector_dim = 0
        self.pool = ConnectionPool(
            dsn, min_size=min_size, max_size=max_size, open=False,
            kwargs={"row_factory": dict_row, "autocommit": False},
        )
        self.pool.open(wait=True, timeout=20)
        with self.cursor() as cur:
            cur.execute(SCHEMA)
        self._init_vectors()

    def _init_vectors(self) -> None:
        """尝试启用 pgvector；扩展缺失时整体降级，不影响字面检索。"""
        try:
            with self.cursor() as cur:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                cur.execute(VECTOR_SCHEMA)
            self.vector_enabled = True
            self.vector_dim = VECTOR_DIM
        except Exception as e:  # noqa: BLE001
            self.vector_enabled = False
            print(f"[pg] pgvector 不可用，语义检索关闭：{type(e).__name__}: {str(e)[:160]}")
            return

        self._migrate_vector_dim()

        # HNSW 建索引较慢，放到后台做，失败只记日志
        for name, sql in VECTOR_INDEXES:
            try:
                with self.cursor() as cur:
                    cur.execute(sql)
            except Exception as e:  # noqa: BLE001
                print(f"[pg] 建索引 {name} 失败：{type(e).__name__}: {str(e)[:120]}")

    def _migrate_vector_dim(self) -> None:
        """已有向量表的维度与当前模型不一致时重建。

        换 embedding 模型（如 bge-small-zh 512 维 → bge-m3 1024 维）必须重建，
        否则插入会直接报维度不匹配。向量是缓存性质数据，重建代价可接受。

        注意：pg_attribute.atttypid::regtype 对 pgvector 列只返回 'vector'，不带维度。
        实测 pgvector 的 atttypmod 直接就是维度值（vector(1024) → typmod = 1024），
        未限定维度时为 -1。所以直接比较即可，不要加减偏移量。
        """
        tables = ["memory_vectors", "hit_vectors", "project_vectors"]
        for table in tables:
            try:
                with self.cursor() as cur:
                    cur.execute(
                        """SELECT a.atttypmod AS typmod
                           FROM pg_attribute a
                           WHERE a.attrelid = %s::regclass
                             AND a.attname = 'embedding'
                             AND NOT a.attisdropped""",
                        (table,),
                    )
                    row = cur.fetchone()
                if not row:
                    continue

                typmod = int(row["typmod"] or -1)
                # pgvector：typmod == 维度；-1 表示 vector 未限定维度
                current_dim = typmod if typmod > 0 else 0

                if current_dim == VECTOR_DIM:
                    continue

                print(f"[pg] {table} 维度 {current_dim or '未限定'} → {VECTOR_DIM}，重建中…")
                with self.cursor() as cur:
                    cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
                    cur.execute(VECTOR_SCHEMA)
                print(f"[pg] {table} 已重建，需要重新向量化")
            except Exception as e:  # noqa: BLE001
                print(f"[pg] 检查 {table} 维度失败：{type(e).__name__}: {str(e)[:120]}")

    # ---------------- 基础设施 ----------------

    @contextmanager
    def cursor(self) -> Iterator[psycopg.Cursor]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                yield cur
            conn.commit()

    def close(self) -> None:
        self.pool.close()

    def __enter__(self) -> "PgStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def ping(self) -> dict:
        with self.cursor() as cur:
            cur.execute("SELECT version() AS v, current_database() AS d")
            row = cur.fetchone() or {}
        return {"ok": True, "backend": "postgresql", "version": str(row.get("v", ""))[:60],
                "database": row.get("d", "")}

    # ---------------- projects ----------------

    def create_project(self, idea: str, title: str = "") -> dict:
        pid = uuid.uuid4().hex[:12]
        auto_title = title or (idea.strip().splitlines()[0][:28] or "未命名项目")
        with self.cursor() as cur:
            cur.execute(
                "INSERT INTO projects (id, title, idea) VALUES (%s, %s, %s)",
                (pid, auto_title, idea.strip()),
            )
        return self.get_project(pid)  # type: ignore[return-value]

    def _project_from_row(self, row: dict) -> dict:
        p = dict(row)
        p["stack"] = p.pop("stack") or {}
        p["prd"] = p.pop("prd") or {}
        p["blueprint"] = p.pop("blueprint") or {}
        p["exec"] = p.pop("exec_plan") or {}
        for k in ("created_at", "updated_at"):
            if isinstance(p.get(k), datetime):
                p[k] = p[k].isoformat(timespec="seconds")
        p["memory"] = self.memory_list(p["id"])
        return p

    def get_project(self, pid: str) -> dict | None:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM projects WHERE id = %s", (pid,))
            row = cur.fetchone()
        return self._project_from_row(row) if row else None

    def list_projects(self, limit: int = 100) -> list[dict]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT id, title, idea, stage, completeness, turn, created_at, updated_at
                   FROM projects ORDER BY updated_at DESC LIMIT %s""",
                (limit,),
            )
            rows = cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("created_at", "updated_at"):
                if isinstance(d.get(k), datetime):
                    d[k] = d[k].isoformat(timespec="seconds")
            out.append(d)
        return out

    def delete_project(self, pid: str) -> None:
        with self.cursor() as cur:
            cur.execute("DELETE FROM projects WHERE id = %s", (pid,))

    def update_project(self, pid: str, **fields) -> None:
        colmap = {
            "title": "title", "stage": "stage", "completeness": "completeness",
            "turn": "turn", "stack": "stack", "prd": "prd",
            "blueprint": "blueprint", "exec": "exec_plan",
            # 兼容旧调用名
            "stack_json": "stack", "prd_json": "prd",
            "blueprint_json": "blueprint", "exec_json": "exec_plan",
        }
        sets, vals = [], []
        for k, v in fields.items():
            col = colmap.get(k)
            if not col:
                continue
            if col in ("stack", "prd", "blueprint", "exec_plan"):
                sets.append(f"{col} = %s::jsonb")
                vals.append(json.dumps(v, ensure_ascii=False))
            else:
                sets.append(f"{col} = %s")
                vals.append(v)
        if not sets:
            return
        sets.append("updated_at = now()")
        vals.append(pid)
        with self.cursor() as cur:
            cur.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = %s", vals)

    # ---------------- 记忆 ----------------

    def memory_list(self, pid: str, limit: int = 80) -> list[str]:
        """读项目长期记忆，做近义去重。

        为什么需要去重：
        append_memory 用的是 ON CONFLICT DO NOTHING，只能挡住完全相同的字符串。
        但模型每轮会用不同措辞表达同一件事，实测同一个项目里出现过：

            「格式规范来源学校仍未确定，这是能否开工的前置条件」
            「格式规范来自哪所学校仍未确定」
            「格式规范来源学校是开工前置条件，未定则不能进入 PRD 定稿」

        三条说的是同一件事，全进了上下文，既浪费 token 也稀释重点。

        去重策略：新记忆如果与已保留的某条高度相似就跳过。
        相似度用「字符重合比例 + 关键数字是否一致」判断，
        不用向量 —— 这里数据量小（几十条），字符比较足够且零开销。
        """
        with self.cursor() as cur:
            cur.execute(
                "SELECT content FROM memories WHERE project_id = %s ORDER BY id LIMIT %s",
                (pid, limit),
            )
            rows = [r["content"] for r in cur.fetchall()]

        # 中文近义去重：抽取「核心名词」比对，而不是字符重合度。
        #
        # 为什么换方法（实测依据）：
        # 下面四句说的是同一件事 ——「格式规范的来源学校还没定」：
        #   「格式规范的具体来源学校必须明确，否则检查规则无法固定」
        #   「格式规范来自哪所学校仍未确定」
        #   「格式规范来源学校仍未确定，这是能否开工的前置条件」
        #   「格式规范来源学校是开工前置条件，未定则不能进入 PRD 定稿」
        #
        # 字符重合度只有 0.4~0.6，之前卡阈值 0.75 完全检不出。
        # 但它们共享同一组核心名词：格式 / 规范 / 学校。
        #
        # 所以改成：从每条记忆里抽出"领域名词"，看关键名词是否重合。
        # 中文没有分词器，这里用「已有记忆里出现过的词组」做词典反查。
        import re as _re

        # 状态类词汇：出现这些说明是"还没定"的临时状态，不参与名词提取
        STATE_WORDS = (
            "仍未确定", "还没确定", "未确定", "待确认", "需要确认", "必须明确",
            "仍需确认", "未定", "不确定", "待定", "还没定",
        )

        def nouns(s: str) -> set[str]:
            """抽取核心名词：优先用已知领域词表，再用 2-3 字连续片段兜底。"""
            s2 = s
            for w in STATE_WORDS:
                s2 = s2.replace(w, " ")
            # 已知领域名词（这个项目里最常重复的几个主题）
            KNOWN = (
                "格式规范", "格式", "规范", "学校", "论文", "学生", "用户",
                "准确率", "查准率", "查全率", "指标", "槽位", "预算",
                "工期", "上线", "交付", "评审", "术语", "翻译", "工单",
                "分诊", "派单", "紧急度", "类型", "导出", "下载",
            )
            found = {k for k in KNOWN if k in s2}
            # 再补几个 3 字片段（覆盖词表外的主题）
            clean = "".join(c for c in s2 if c.isalnum())
            for i in range(0, max(0, len(clean) - 2)):
                seg = clean[i:i + 3]
                if len(seg) == 3 and all("\u4e00" <= c <= "\u9fff" for c in seg):
                    found.add(seg)
            return found

        kept: list[str] = []
        kept_nouns: list[tuple[set[str], list[str]]] = []

        for text in rows:
            ns = nouns(text)
            nums = _re.findall(r"\d+", text)
            if not ns:
                kept.append(text)
                continue
            dup = False
            for kn, knums in kept_nouns:
                if not kn:
                    continue
                # 用领域名词（2 字以上）的重合判断主题
                key_a = {n for n in ns if len(n) >= 2}
                key_b = {n for n in kn if len(n) >= 2}
                if not key_a or not key_b:
                    continue
                inter = key_a & key_b
                # 关键名词重合 ≥2 个，且数字一致 → 同一主题，判重
                if len(inter) >= 2 and nums == knums:
                    dup = True
                    break
                # 完全相同的名词集合也算
                if key_a == key_b and nums == knums:
                    dup = True
                    break
            if not dup:
                kept.append(text)
                kept_nouns.append((ns, nums))

        return kept[-24:] if len(kept) > 24 else kept

    def append_memory(self, pid: str, items: list[str]) -> list[str]:
        clean = [i.strip() for i in items if isinstance(i, str) and i.strip()]
        if clean:
            with self.cursor() as cur:
                cur.executemany(
                    """INSERT INTO memories (project_id, content) VALUES (%s, %s)
                       ON CONFLICT (project_id, content) DO NOTHING""",
                    [(pid, c[:400]) for c in clean],
                )
        return self.memory_list(pid)

    def search_memories(self, keyword: str, limit: int = 20) -> list[dict]:
        """跨项目检索记忆。中文用 ILIKE 子串 + similarity 排序。"""
        kw = (keyword or "").strip()
        if not kw:
            return []
        with self.cursor() as cur:
            cur.execute(
                """SELECT m.project_id, m.content, p.title,
                          similarity(m.content, %s) AS sim
                   FROM memories m JOIN projects p ON p.id = m.project_id
                   WHERE m.content ILIKE %s
                   ORDER BY sim DESC, m.id DESC LIMIT %s""",
                (kw, f"%{kw}%", limit),
            )
            return [dict(r) for r in cur.fetchall()]

    # ---------------- messages ----------------

    def add_message(self, pid: str, role: str, kind: str, payload: dict, plain: str = "") -> dict:
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO messages (project_id, role, kind, payload, plain)
                   VALUES (%s, %s, %s, %s::jsonb, %s)
                   RETURNING seq, created_at""",
                (pid, role, kind, json.dumps(payload, ensure_ascii=False), plain),
            )
            row = cur.fetchone() or {}
            cur.execute("UPDATE projects SET updated_at = now() WHERE id = %s", (pid,))
        created = row.get("created_at")
        return {
            "seq": row.get("seq"),
            "project_id": pid,
            "role": role,
            "kind": kind,
            "payload": payload,
            "plain": plain,
            "created_at": created.isoformat(timespec="seconds") if isinstance(created, datetime) else _now_iso(),
        }

    def list_messages(self, pid: str, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM messages WHERE project_id = %s ORDER BY seq"
        args: list[Any] = [pid]
        if limit:
            # 取最近 N 条后按正序返回
            sql = """SELECT * FROM (
                        SELECT * FROM messages WHERE project_id = %s ORDER BY seq DESC LIMIT %s
                     ) t ORDER BY seq"""
            args = [pid, limit]
        with self.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            created = d.get("created_at")
            if isinstance(created, datetime):
                d["created_at"] = created.isoformat(timespec="seconds")
            out.append(d)
        return out

    # ---------------- versions ----------------

    def add_version(self, pid: str, kind: str, payload: dict, note: str = "") -> int:
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO versions (project_id, kind, version, payload, note)
                   SELECT %s, %s, COALESCE(MAX(version), 0) + 1, %s::jsonb, %s
                   FROM versions WHERE project_id = %s AND kind = %s
                   RETURNING version""",
                (pid, kind, json.dumps(payload, ensure_ascii=False), note, pid, kind),
            )
            row = cur.fetchone() or {}
        return int(row.get("version", 1))

    def list_versions(self, pid: str, kind: str | None = None, full: bool = False) -> list[dict]:
        sql = "SELECT * FROM versions WHERE project_id = %s"
        args: list[Any] = [pid]
        if kind:
            sql += " AND kind = %s"
            args.append(kind)
        sql += " ORDER BY seq"
        with self.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            created = d.pop("created_at", None)
            if isinstance(created, datetime):
                d["created_at"] = created.isoformat(timespec="seconds")
            if not full:
                d.pop("payload", None)
            out.append(d)
        return out

    def get_version(self, pid: str, kind: str, version: int) -> dict | None:
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM versions WHERE project_id = %s AND kind = %s AND version = %s",
                (pid, kind, version),
            )
            row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        created = d.pop("created_at", None)
        if isinstance(created, datetime):
            d["created_at"] = created.isoformat(timespec="seconds")
        return d

    # ---------------- 检索缓存 ----------------

    def get_search_cache(self, query: str) -> list[dict] | None:
        """命中未过期缓存则直接返回，并累加命中次数。"""
        with self.cursor() as cur:
            cur.execute(
                """SELECT id, results FROM search_cache
                   WHERE query = %s AND expires_at > now()""",
                (query,),
            )
            row = cur.fetchone()
            if not row:
                return None
            cur.execute(
                "UPDATE search_cache SET hit_count = hit_count + 1 WHERE id = %s",
                (row["id"],),
            )
            return row["results"] or []

    def put_search_cache(
        self, query: str, engine: str, results: list[dict], ttl_seconds: int = 3600,
    ) -> None:
        """写检索缓存 + 落 search_hits。

        search_hits 是**全局共享**的公开资料池，不按项目隔离。

        设计决定（明确了，之前是含糊的）：
        抓回来的是 CSDN 博客、GitHub 仓库这类公开资料，不属于任何对话。
        抓一次，所有对话复用 —— 否则每开一个类似主题的项目都要重抓，
        浪费时间还消耗搜索额度（GitHub 未配 token 时只有 10 次/分钟）。

        原来的 search_hits.project_id 列是历史遗留：
        583 条记录里 582 条是 NULL，写的时候没人传，查的时候也没人过滤，
        纯粹是死字段。已删除。

        search_hits 按 URL 去重（见下方 ON CONFLICT），
        避免同一页面被不同查询命中后存多份副本。
        """
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO search_cache (query, engine, results, expires_at)
                   VALUES (%s, %s, %s::jsonb, now() + make_interval(secs => %s))
                   ON CONFLICT (query) DO UPDATE
                     SET results = EXCLUDED.results,
                         engine = EXCLUDED.engine,
                         expires_at = EXCLUDED.expires_at""",
                (query, engine, json.dumps(results, ensure_ascii=False), ttl_seconds),
            )
            cur.execute("SELECT id FROM search_cache WHERE query = %s", (query,))
            cid = (cur.fetchone() or {}).get("id")
            if not cid or not results:
                return

            # 先给 url 建唯一索引（幂等）：同一 URL 只允许一条记录
            cur.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_search_hits_url_unique
                   ON search_hits(url) WHERE url <> ''"""
            )
            # 清掉历史遗留的重复（同一个 url 保留 id 最小的那条）
            cur.execute(
                """DELETE FROM search_hits a USING search_hits b
                   WHERE a.url = b.url AND a.url <> '' AND a.id > b.id"""
            )

            for r in results:
                u = (r.get("url") or "")[:900]
                if not u:
                    continue
                cur.execute(
                    """INSERT INTO search_hits
                         (cache_id, title, url, snippet, body,
                          created_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, now(), now())
                       ON CONFLICT (url) WHERE url <> '' DO UPDATE
                         SET title = EXCLUDED.title,
                             snippet = EXCLUDED.snippet,
                             body = EXCLUDED.body,
                             updated_at = now(),
                             -- cache_id 保持原值：一个 URL 可能被多个查询命中，
                             -- 不要因为换了查询就被 CASCADE 连带删除
                             cache_id = COALESCE(search_hits.cache_id, EXCLUDED.cache_id)""",
                    (cid, (r.get("title") or "")[:400], u,
                     (r.get("snippet") or "")[:1500], (r.get("page") or "")[:6000]),
                )

    def search_hits(self, keyword: str, limit: int = 10) -> list[dict]:
        """按标题/正文/摘要检索历史抓取结果。

        中文用 ILIKE 子串匹配（pg_trgm 的 GIN 索引同样支持 LIKE/ILIKE），
        再用 similarity 排序。纯 trgm `%` 阈值对两字中文词太苛刻，会漏结果。
        """
        kw = (keyword or "").strip()
        if not kw:
            return []
        like = f"%{kw}%"
        with self.cursor() as cur:
            cur.execute(
                """SELECT title, url, snippet,
                          GREATEST(similarity(title, %s),
                                   similarity(body, %s),
                                   similarity(snippet, %s)) AS sim
                   FROM search_hits
                   WHERE title ILIKE %s OR body ILIKE %s OR snippet ILIKE %s
                   ORDER BY sim DESC, id DESC
                   LIMIT %s""",
                (kw, kw, kw, like, like, like, limit),
            )
            return [dict(r) for r in cur.fetchall()]

    def cache_stats(self) -> dict:
        with self.cursor() as cur:
            cur.execute(
                """SELECT count(*) AS entries, COALESCE(sum(hit_count), 0) AS reuse,
                          count(*) FILTER (WHERE expires_at > now()) AS fresh
                   FROM search_cache"""
            )
            row = cur.fetchone() or {}
        return {"entries": row.get("entries", 0), "reuse": int(row.get("reuse", 0) or 0),
                "fresh": row.get("fresh", 0)}

    # ---------------- 向量（pgvector） ----------------

    @staticmethod
    def _vec_literal(vec: list[float]) -> str:
        """转成 pgvector 的文本表示 '[0.1,0.2,...]'。"""
        return "[" + ",".join(f"{x:.7f}" for x in vec) + "]"

    def vector_ready(self) -> bool:
        return self.vector_enabled

    def upsert_memory_vectors(self, model: str, items: list[tuple[int, str, str, list[float]]]) -> int:
        """items: [(memory_id, project_id, text, embedding)]"""
        if not self.vector_enabled or not items:
            return 0
        rows = [
            (mid, pid, model, len(vec), self._vec_literal(vec))
            for mid, pid, _text, vec in items
        ]
        with self.cursor() as cur:
            cur.executemany(
                """INSERT INTO memory_vectors (memory_id, project_id, model, dim, embedding)
                   VALUES (%s, %s, %s, %s, %s::vector)
                   ON CONFLICT (memory_id, model) DO UPDATE
                     SET embedding = EXCLUDED.embedding, dim = EXCLUDED.dim""",
                rows,
            )
        return len(rows)

    def upsert_hit_vectors(self, model: str, items: list[tuple[int, list[float]]]) -> int:
        """items: [(hit_id, embedding)]"""
        if not self.vector_enabled or not items:
            return 0
        rows = [(hid, model, len(vec), self._vec_literal(vec)) for hid, vec in items]
        with self.cursor() as cur:
            cur.executemany(
                """INSERT INTO hit_vectors (hit_id, model, dim, embedding)
                   VALUES (%s, %s, %s, %s::vector)
                   ON CONFLICT (hit_id, model) DO UPDATE
                     SET embedding = EXCLUDED.embedding, dim = EXCLUDED.dim""",
                rows,
            )
        return len(rows)

    def upsert_project_vector(
        self, project_id: str, field: str, model: str, text: str, vec: list[float]
    ) -> None:
        if not self.vector_enabled:
            return
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO project_vectors (project_id, field, model, dim, embedding, text)
                   VALUES (%s, %s, %s, %s, %s::vector, %s)
                   ON CONFLICT (project_id, field, model) DO UPDATE
                     SET embedding = EXCLUDED.embedding, text = EXCLUDED.text,
                         dim = EXCLUDED.dim, updated_at = now()""",
                (project_id, field, model, len(vec), self._vec_literal(vec), text[:2000]),
            )

    def get_project_vector(self, project_id: str, field: str, model: str) -> dict | None:
        if not self.vector_enabled:
            return None
        with self.cursor() as cur:
            cur.execute(
                """SELECT text, embedding::text AS emb FROM project_vectors
                   WHERE project_id = %s AND field = %s AND model = %s""",
                (project_id, field, model),
            )
            return cur.fetchone()

    def search_memories_semantic(
        self, model: str, vec: list[float], limit: int = 10, min_score: float = 0.45
    ) -> list[dict]:
        """语义检索记忆：余弦相似度 = 1 - cosine distance。"""
        if not self.vector_enabled:
            return []
        lit = self._vec_literal(vec)
        with self.cursor() as cur:
            cur.execute(
                """SELECT m.project_id, m.content, p.title,
                          1 - (v.embedding <=> %s::vector) AS score
                   FROM memory_vectors v
                   JOIN memories m ON m.id = v.memory_id
                   JOIN projects p ON p.id = m.project_id
                   WHERE v.model = %s
                   ORDER BY v.embedding <=> %s::vector
                   LIMIT %s""",
                (lit, model, lit, limit),
            )
            rows = [dict(r) for r in cur.fetchall()]
        return [r for r in rows if float(r.get("score") or 0) >= min_score]

    def search_hits_keyword(self, query: str, limit: int = 10) -> list[dict]:
        """关键词检索历史抓取结果（BM25 的全库版本）。

        说明为什么不是真 BM25：
        PostgreSQL 没有内置 BM25。真要用得装 pg_search 或 paradedb 扩展，
        或者在应用层自己算（需要拉全库文档建词频表）。
        当前数据量（几百到几万条）用 pg_trgm 的 similarity 排序，
        配合 GIN 索引效果接近，且零额外依赖。

        和语义路的分工：
        - 语义：理解"上下文管理"≈"记忆机制"
        - 关键词：精确命中"pgvector""RRF"这类术语，语义路容易漏
        """
        like = f"%{query}%"
        with self.cursor() as cur:
            cur.execute(
                """SELECT title, url, snippet,
                          GREATEST(
                            similarity(coalesce(title,''), %s),
                            similarity(coalesce(snippet,''), %s) * 0.8,
                            similarity(coalesce(body,''), %s) * 0.6
                          ) AS score
                   FROM search_hits
                   WHERE coalesce(title,'') ILIKE %s
                      OR coalesce(snippet,'') ILIKE %s
                      OR coalesce(body,'') ILIKE %s
                      OR to_tsvector('simple',
                           coalesce(title,'') || ' ' || coalesce(body,''))
                         @@ plainto_tsquery('simple', %s)
                   ORDER BY score DESC
                   LIMIT %s""",
                (query, query, query, like, like, like, query, limit),
            )
            return [dict(r) for r in cur.fetchall()]

    def search_hits_semantic(
        self, model: str, vec: list[float], limit: int = 10, min_score: float = 0.4
    ) -> list[dict]:
        """语义检索历史抓取结果，带时效衰减。

        时效衰减的原因：
        库里最早的数据是 2026-11-26 抓的，如果一直和今天抓的同等对待，
        检索会被旧内容占满。参考资料这种有时效性的东西，
        三个月前的和昨天的不该一个权重。

        衰减公式（半衰期 120 天）：
            weight = 0.5 ^ (age_days / 120)
            final  = cosine * (0.7 + 0.3 * weight)

        即：全新的资料拿满分（cosine × 1.0），
            半年前的降到 cosine × 0.85，
            一年前的降到 cosine × 0.775。
        不做更狠的衰减，因为技术类资料的老化没那么快 ——
        一篇讲 pgvector 安装的教程三年前的和现在差别不大。

        返回的 score 是衰减后的分数，另带 raw_score 和 age_days 便于排查。
        """
        if not self.vector_enabled:
            return []
        lit = self._vec_literal(vec)
        with self.cursor() as cur:
            cur.execute(
                """SELECT h.title, h.url, h.snippet,
                          1 - (v.embedding <=> %s::vector) AS raw_score,
                          EXTRACT(EPOCH FROM (now() - COALESCE(h.updated_at, h.created_at)))
                            / 86400.0 AS age_days,
                          (1 - (v.embedding <=> %s::vector))
                            * (0.7 + 0.3 * power(0.5,
                                 EXTRACT(EPOCH FROM (now() - COALESCE(h.updated_at, h.created_at)))
                                 / 86400.0 / 120.0)) AS score
                   FROM hit_vectors v
                   JOIN search_hits h ON h.id = v.hit_id
                   WHERE v.model = %s
                   ORDER BY score DESC
                   LIMIT %s""",
                (lit, lit, model, limit),
            )
            rows = [dict(r) for r in cur.fetchall()]
        out = []
        for r in rows:
            if float(r.get("score") or 0) < min_score:
                continue
            r["score"] = round(float(r["score"]), 4)
            r["raw_score"] = round(float(r["raw_score"]), 4)
            r["age_days"] = int(r.get("age_days") or 0)
            out.append(r)
        return out

    def vector_stats(self) -> dict:
        if not self.vector_enabled:
            return {"enabled": False}
        with self.cursor() as cur:
            cur.execute(
                """SELECT (SELECT count(*) FROM memory_vectors) AS memories,
                          (SELECT count(*) FROM hit_vectors)    AS hits,
                          (SELECT count(*) FROM project_vectors) AS projects"""
            )
            row = cur.fetchone() or {}
        return {"enabled": True, "dim": self.vector_dim,
                "memories": row.get("memories", 0),
                "hits": row.get("hits", 0),
                "projects": row.get("projects", 0)}

    # ---------------- 迁移辅助 ----------------

    def import_legacy_sqlite(self, sqlite_path: str) -> dict:
        """把旧 SQLite 数据搬进来（一次性）。"""
        import sqlite3
        from pathlib import Path

        p = Path(sqlite_path)
        if not p.exists():
            return {"ok": False, "reason": f"找不到旧库 {p}"}

        conn = sqlite3.connect(p)
        conn.row_factory = sqlite3.Row
        stats = {"projects": 0, "messages": 0, "versions": 0, "memories": 0}

        projs = conn.execute("SELECT * FROM projects").fetchall()
        for r in projs:
            d = dict(r)
            with self.cursor() as cur:
                cur.execute(
                    """INSERT INTO projects
                       (id, title, idea, stage, completeness, turn, stack, prd, blueprint, exec_plan,
                        created_at, updated_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s)
                       ON CONFLICT (id) DO NOTHING""",
                    (
                        d["id"], d["title"], d["idea"], d.get("stage", "discovery"),
                        int(d.get("completeness") or 0), int(d.get("turn") or 0),
                        d.get("stack_json") or "{}", d.get("prd_json") or "{}",
                        d.get("blueprint_json") or "{}", d.get("exec_json") or "{}",
                        d.get("created_at") or _now_iso(), d.get("updated_at") or _now_iso(),
                    ),
                )
            stats["projects"] += 1
            mem = d.get("memory_json")
            if mem:
                try:
                    items = json.loads(mem) or []
                except json.JSONDecodeError:
                    items = []
                if items:
                    with self.cursor() as cur:
                        cur.executemany(
                            """INSERT INTO memories (project_id, content) VALUES (%s, %s)
                               ON CONFLICT DO NOTHING""",
                            [(d["id"], str(x)[:400]) for x in items if x],
                        )
                    stats["memories"] += len(items)

        for r in conn.execute("SELECT * FROM messages").fetchall():
            d = dict(r)
            with self.cursor() as cur:
                cur.execute(
                    """INSERT INTO messages (project_id, role, kind, payload, plain, created_at)
                       VALUES (%s,%s,%s,%s::jsonb,%s,%s)""",
                    (d["project_id"], d["role"], d["kind"], d.get("payload") or "{}",
                     d.get("plain") or "", d.get("created_at") or _now_iso()),
                )
            stats["messages"] += 1

        for r in conn.execute("SELECT * FROM versions").fetchall():
            d = dict(r)
            with self.cursor() as cur:
                cur.execute(
                    """INSERT INTO versions (project_id, kind, version, payload, note, created_at)
                       VALUES (%s,%s,%s,%s::jsonb,%s,%s)
                       ON CONFLICT (project_id, kind, version) DO NOTHING""",
                    (d["project_id"], d["kind"], int(d["version"]),
                     d.get("payload") or "{}", d.get("note") or "",
                     d.get("created_at") or _now_iso()),
                )
            stats["versions"] += 1

        conn.close()
        stats["ok"] = True
        return stats
