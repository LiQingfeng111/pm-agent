"""语义检索服务：把 embedding 与 pgvector 串起来，含关键词降级。

三层能力：
1. 项目级话题一致性：新说法 vs 旧需求，判断是不是同一个产品（替代纯靠模型判断）
2. 记忆检索：以前有没有记过相关的约束/偏好
3. 检索结果复用：以前抓过的资料，语义相近的直接拿来参考

所有方法在 embedding 或 pgvector 不可用时返回空/None，调用方退回关键词检索，
保证功能整体不失效。
"""
from __future__ import annotations

from . import embed
from .config import settings
from .store_pg import PgStore


class VectorService:
    def __init__(self, store: PgStore):
        self.store = store

    # ---------------- 状态 ----------------

    def ready(self) -> bool:
        return self.store.vector_ready() and embed.available()

    def status(self) -> dict:
        st = embed.status()
        st["vector_table"] = self.store.vector_enabled
        st["stats"] = self.store.vector_stats() if self.store.vector_enabled else {}
        return st

    @property
    def model(self) -> str:
        return settings.EMBED_MODEL

    # ---------------- 记忆 ----------------

    async def index_project_memories(self, project_id: str) -> int:
        """给一个项目的记忆补向量（新加记忆后调用）。"""
        if not self.ready():
            return 0
        rows = await self._pending_memories(project_id)
        if not rows:
            return 0
        vecs = await embed.embed([r["content"] for r in rows])
        if not vecs:
            return 0
        items = [
            (int(r["id"]), project_id, r["content"], v)
            for r, v in zip(rows, vecs)
        ]
        n = self.store.upsert_memory_vectors(self.model, items)
        return n

    async def _pending_memories(self, project_id: str, limit: int = 80) -> list[dict]:
        """还没向量化的记忆。"""
        with self.store.cursor() as cur:
            cur.execute(
                """SELECT m.id, m.content FROM memories m
                   LEFT JOIN memory_vectors v
                     ON v.memory_id = m.id AND v.model = %s
                   WHERE m.project_id = %s AND v.id IS NULL
                   ORDER BY m.id LIMIT %s""",
                (self.model, project_id, limit),
            )
            return [dict(r) for r in cur.fetchall()]

    async def search_memories(self, text: str, limit: int = 6) -> list[dict]:
        """语义找相关记忆；不可用时返回 []，上层退回关键词。"""
        if not self.ready() or not (text or "").strip():
            return []
        vecs = await embed.embed([text])
        if not vecs:
            return []
        return self.store.search_memories_semantic(
            self.model, vecs[0], limit=limit, min_score=settings.EMBED_MIN_SCORE
        )

    # ---------------- 检索结果 ----------------

    async def index_search_results(self, since_minutes: int = 0, batch: int = 200) -> int:
        """给抓取结果补向量。

        修复说明：原来 since_minutes 默认 120，只补"最近两小时"抓的，
        更早的永远补不上 —— 实测库里 340 条有 207 条（61%）没有向量，
        语义检索根本搜不到它们。

        现在默认 0 = 不设时间窗口，把所有缺向量的都补上。
        分批处理避免一次编码太多把内存打满。
        """
        if not self.ready():
            return 0

        total = 0
        while True:
            with self.store.cursor() as cur:
                if since_minutes > 0:
                    cur.execute(
                        """SELECT h.id, h.title, h.snippet, h.body FROM search_hits h
                           LEFT JOIN hit_vectors v ON v.hit_id = h.id AND v.model = %s
                           WHERE v.id IS NULL
                             AND h.created_at > now() - make_interval(mins => %s)
                           ORDER BY h.id DESC LIMIT %s""",
                        (self.model, since_minutes, batch),
                    )
                else:
                    cur.execute(
                        """SELECT h.id, h.title, h.snippet, h.body FROM search_hits h
                           LEFT JOIN hit_vectors v ON v.hit_id = h.id AND v.model = %s
                           WHERE v.id IS NULL
                           ORDER BY h.id DESC LIMIT %s""",
                        (self.model, batch),
                    )
                rows = [dict(r) for r in cur.fetchall()]
            if not rows:
                break

            # 标题 + 摘要 + 正文开头一起编码，召回更准
            texts = [
                f"{r['title']}。{r.get('snippet') or ''}。{(r.get('body') or '')[:200]}"[:512]
                for r in rows
            ]
            vecs = await embed.embed(texts)
            if not vecs or len(vecs) != len(rows):
                break
            n = self.store.upsert_hit_vectors(
                self.model, [(int(r["id"]), v) for r, v in zip(rows, vecs)]
            )
            total += n
            if len(rows) < batch:
                break
        return total

    async def search_hits(self, text: str, limit: int = 8) -> list[dict]:
        """语义召回历史资料，供调研时复用。"""
        if not self.ready() or not (text or "").strip():
            return []
        vecs = await embed.embed([text])
        if not vecs:
            return []
        return self.store.search_hits_semantic(self.model, vecs[0], limit=limit, min_score=0.4)

    # ---------------- 话题一致性 ----------------

    async def topic_similarity(self, project_id: str, new_text: str) -> dict | None:
        """把新说法与该项目的核心需求做语义比对。

        返回 {score, previous, drift} 或 None。
        drift=True 表示语义距离明显偏远，可能是换了话题。
        """
        if not self.ready() or not (new_text or "").strip():
            return None

        prev = self.store.get_project_vector(project_id, "core", self.model)
        vecs = await embed.embed([new_text])
        if not vecs:
            return None

        if not prev:
            # 第一次：把当前新说法存成基线
            self.store.upsert_project_vector(
                project_id, "core", self.model, new_text, vecs[0]
            )
            return None

        prev_vec = [float(x) for x in str(prev["emb"]).strip("[]").split(",") if x]
        # 余弦相似度（两边都已归一化，直接内积）
        score = sum(a * b for a, b in zip(prev_vec, vecs[0]))
        return {
            "score": round(score, 4),
            "previous": (prev.get("text") or "")[:120],
            "drift": score < settings.EMBED_MIN_SCORE,
        }

    async def update_topic(self, project_id: str, text: str) -> None:
        """换方向后重置话题基线。"""
        if not self.ready() or not (text or "").strip():
            return
        vecs = await embed.embed([text])
        if vecs:
            self.store.upsert_project_vector(project_id, "core", self.model, text, vecs[0])

    # ---------------- 语义匹配（给自检用） ----------------

    async def match_many(
        self, queries: list[str], candidates: list[str], threshold: float = 0.60
    ) -> dict[str, list[dict]]:
        """批量语义匹配：每个 query 在 candidates 里找语义相近的项。

        用途：替代 verify.py 里的字符串包含匹配。
        「术语表管理」和「POST /api/glossaries」字符串对不上，
        但语义上是一回事 —— 这个只有向量能判断。

        返回 {query: [{"text": candidate, "score": 0.82, "index": 3}, ...]}
        """
        if not self.ready():
            return {}
        qs = [q for q in dict.fromkeys(queries) if q and q.strip()]
        cs = [c for c in candidates if c and c.strip()]
        if not qs or not cs:
            return {}

        # 一次编码全部（query + candidate），减少调用次数
        all_texts = qs + cs
        vecs = await embed.embed(all_texts)
        if not vecs or len(vecs) != len(all_texts):
            return {}

        q_vecs = vecs[: len(qs)]
        c_vecs = vecs[len(qs):]

        out: dict[str, list[dict]] = {}
        for q, qv in zip(qs, q_vecs):
            scored = []
            for i, (c, cv) in enumerate(zip(cs, c_vecs)):
                # 都已归一化，点积即余弦相似度
                score = sum(a * b for a, b in zip(qv, cv))
                if score >= threshold:
                    scored.append({"text": c, "score": round(score, 4), "index": i})
            scored.sort(key=lambda x: -x["score"])
            out[q] = scored[:3]
        return out

    async def is_semantically_covered(
        self, feature: str, api_texts: list[str], threshold: float = 0.5
    ) -> tuple[bool, float]:
        """判断某个功能在接口集合里是否语义上被覆盖。

        返回 (是否覆盖, 最高相似度)。
        """
        if not self.ready() or not api_texts:
            return False, 0.0
        m = await self.match_many([feature], api_texts, threshold=0.0)
        hits = m.get(feature) or []
        if not hits:
            return False, 0.0
        best = hits[0]["score"]
        return best >= threshold, best
