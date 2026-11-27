"""交付前自检：用代码规则找出硬伤，不依赖模型判断。

设计原则：
1. **只查能客观判断的**，不评价"好不好"
2. **每条问题必须指向具体位置**，能让人立刻去改
3. **分级**：error 阻止交付，warn 提示用户确认

为什么用规则而非模型：
模型评审有幻觉风险，且同样的输入可能给出不同结论。
规则检查是确定性的 —— 同样输入必然同样输出，可以进 CI。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Issue:
    level: str          # error | warn | info
    code: str           # 唯一标识，便于统计和文档引用
    where: str          # 具体位置
    detail: str         # 问题描述
    fix_hint: str = ""  # 怎么改


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    def add(self, level: str, code: str, where: str, detail: str, fix_hint: str = "") -> None:
        self.issues.append(Issue(level, code, where, detail, fix_hint))

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warns(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warn"]

    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok(),
            "errors": len(self.errors),
            "warns": len(self.warns),
            "issues": [
                {"level": i.level, "code": i.code, "where": i.where,
                 "detail": i.detail, "fix_hint": i.fix_hint}
                for i in self.issues
            ],
        }


# 语义匹配结果缓存：feature 名 → (是否覆盖, 相似度, 匹配到的接口)
# 由 verify_async 填入，check_consistency 读它。这样同步规则检查
# 也能用上向量判断，而不用把整个 verify 改成 async。
_sem_cache: dict[str, tuple[bool, float, str]] = {}


# ---------------------------------------------------------------------------
# 检查项
# ---------------------------------------------------------------------------

def check_prd(prd: dict, report: Report) -> None:
    """PRD 自身的完整性。"""
    feats = prd.get("mvp_features") or []
    contract = prd.get("data_contract") or []
    metrics = prd.get("metrics") or []
    non_goals = prd.get("non_goals") or []

    if not feats:
        report.add("error", "PRD-001", "mvp_features", "没有任何功能定义")

    # 每个功能必须有优先级
    no_prio = [f.get("name", "?") for f in feats if not f.get("priority")]
    if no_prio:
        report.add("error", "PRD-002", "mvp_features",
                   f"{len(no_prio)} 个功能缺优先级：{', '.join(no_prio[:3])}",
                   "补 P0/P1/P2")

    # 每个指标必须有测法
    no_how = [m.get("name", "?") for m in metrics if not m.get("how")]
    if no_how:
        report.add("warn", "PRD-003", "metrics",
                   f"{len(no_how)} 个指标没有测量方法：{', '.join(no_how[:3])}",
                   "补 how 字段，否则无法验收")

    # 指标里的数字无法追溯到用户输入 → 标记为待确认
    if metrics:
        report.add("info", "PRD-004", "metrics",
                   f"共 {len(metrics)} 个指标，其中数值型目标需确认是否来自用户输入",
                   "指标中的数字若为模型推测，应与用户核对该基线")

    if not contract:
        report.add("error", "PRD-005", "data_contract",
                   "没有数据契约，落地阶段无法生成对应接口")
    if not non_goals:
        report.add("warn", "PRD-006", "non_goals",
                   "没有明确非目标，容易范围蔓延")


def check_consistency(prd: dict, ex: dict, report: Report) -> None:
    """PRD 与落地包之间的一致性 —— 这是最关键的检查。

    匹配策略分两级：
    1. 优先用语义匹配结果（_sem_cache，由 verify_async 预先算好）
    2. 语义不可用时退回字符串匹配

    为什么需要语义：功能名「术语表管理」和接口「POST /api/glossaries」
    字符串对不上，但语义上是同一个东西。纯字符串匹配会全部误报。
    """
    feats = prd.get("mvp_features") or []
    contract = prd.get("data_contract") or []
    apis = ex.get("api_spec") or []
    tasks = ex.get("tasks") or []
    acceptance = ex.get("acceptance") or []

    api_text = " ".join(
        f"{a.get('path','')} {a.get('req','')} {a.get('resp','')}" for a in apis
    ).lower()
    task_text = " ".join(
        f"{t.get('title','')} {t.get('desc','')}" for t in tasks
    ).lower()

    # ---- 1. 每个 P0 功能是否被覆盖 ----
    for f in feats:
        if f.get("priority") != "P0":
            continue
        name = (f.get("name") or "").strip()
        if len(name) < 2:
            continue

        # 语义结果优先
        sem = _sem_cache.get(name)

        # 字符串匹配作为兜底
        cands = {name}
        main = re.sub(r"[（(].*?[)）]", "", name).strip()
        if len(main) >= 2:
            cands.add(main)
        for part in re.split(r"[的与和、及（）()\s]+", main):
            if len(part) >= 2:
                cands.add(part)
        str_task = any(c in task_text for c in cands)
        str_api = any(c in api_text for c in cands)

        if sem is not None:
            covered, score, matched = sem
            if not covered:
                report.add("error", "CON-001", f"功能「{name}」(P0)",
                           f"任务与接口里都找不到语义对应的内容（最高相似度 {score:.2f}）",
                           f"补一条覆盖该功能的任务与接口。可参考：{matched or '无'}")
            else:
                # 语义上覆盖了，但要看是任务覆盖还是接口覆盖
                if not str_api and score < 0.68:
                    report.add("info", "CON-002", f"功能「{name}」(P0)",
                               f"语义最接近的是「{matched[:40]}」（相似度 {score:.2f}），"
                               f"略低，确认是否真覆盖")
        else:
            # 语义不可用，用字符串
            if not str_task:
                report.add("error", "CON-001", f"功能「{name}」(P0)",
                           "任务拆解里没有覆盖这个功能", "补一条对应任务")
            if not str_api:
                report.add("warn", "CON-002", f"功能「{name}」(P0)",
                           "接口描述里找不到对应内容", "确认是否需要专门接口")

    # ---- 2. 接口数量是否够 ----
    # 只有语义不可用时才按数量粗略判断。
    # 语义可用时，覆盖情况已经由 CON-001/CON-004 逐项判定，
    # 再按数量算会重复报警（一个接口可覆盖多个功能）。
    p0_count = sum(1 for f in feats if f.get("priority") == "P0")
    if p0_count and len(apis) < p0_count and not _sem_cache:
        report.add("warn", "CON-003", "api_spec",
                   f"{p0_count} 个 P0 功能但只有 {len(apis)} 个接口，可能覆盖不全")

    # ---- 3. 数据契约的实体名是否出现在接口里 ----
    # 判断策略（实测踩坑后调整）：
    #
    # 原来只看语义相似度，结果 CON-004 在 6 个项目里报了 14 次，
    # 全是误报：数据实体「工单」明明有 /api/tickets 等 4 个接口对应，
    # 但相似度只有 0.47 —— 因为接口描述写的是"JSON 数组，每项：body、
    # subject、channel"，压根没出现"工单"两个字，纯语义救不回来。
    #
    # 现在改成分层判断：
    # 1. 路径/字段名精确匹配（最可靠）—— /api/tickets ↔ 工单
    # 2. 中文子串匹配
    # 3. 语义兜底（前两者都不中时才用，且门槛更低）
    ENTITY_EN_MAP = {
        "工单": ["ticket", "tickets"],
        "派单": ["dispatch", "assignment"],
        "规则": ["config", "configs", "rule", "rules"],
        "日志": ["log", "logs", "task", "tasks"],
        "术语": ["glossar", "term", "terms"],
        "批次": ["batch", "batches"],
        "文档": ["doc", "docs", "document", "file", "files"],
        "用户": ["user", "users"],
        "订单": ["order", "orders"],
        "商品": ["product", "products", "item", "items"],
        "会议": ["meeting", "meetings", "room", "rooms"],
        "论文": ["paper", "thesis", "document"],
        "简历": ["resume", "cv"],
        "审核": ["review", "audit"],
        "指标": ["metric", "metrics", "stat", "stats"],
        "任务": ["task", "tasks", "job", "jobs"],
    }

    for c in contract:
        entity = (c.get("entity") or "").strip()
        if not entity:
            continue

        # 实体名可能带英文括注，拆出来
        ens = re.findall(r"[（(]([A-Za-z][A-Za-z0-9_]*)", entity)
        zh = re.sub(r"[（(].*?[)）]", "", entity).strip()

        # --- 判据 1：路径里有没有对应的英文词 ---
        probes: list[str] = [e.lower() for e in ens]
        for kw, mapping in ENTITY_EN_MAP.items():
            if kw in zh:
                probes.extend(mapping)
        # 中文名按 2 字切分，用于字段名比对（如「任务与日志」→「任务」「日志」）
        zh_parts = [p for p in re.split(r"[与和、及]", zh) if len(p) >= 2]
        for p in zh_parts:
            for kw, mapping in ENTITY_EN_MAP.items():
                if kw in p:
                    probes.extend(mapping)

        path_text = " ".join(
            f"{a.get('path','')} {a.get('req','')} {a.get('resp','')}".lower()
            for a in apis
        )
        hit_path = any(p in path_text for p in dict.fromkeys(probes) if p)

        # --- 判据 2：中文子串 ---
        hit_zh = bool(zh and len(zh) >= 2 and zh in path_text)
        if not hit_zh and zh_parts:
            hit_zh = any(p in path_text for p in zh_parts)

        if hit_path or hit_zh:
            continue  # 明确有对应接口，不报

        # --- 判据 3：语义兜底 ---
        sem = _sem_cache.get(f"entity::{entity}")
        if sem is not None:
            covered, score, matched = sem
            if not covered:
                report.add("warn", "CON-004", f"数据实体「{entity}」",
                           f"接口里找不到对应（路径无关键词，语义最高 {score:.2f}）",
                           "确认这个实体靠哪个接口读写")
            continue

        report.add("warn", "CON-004", f"数据实体「{entity}」",
                   "接口里没有明显的对应路径，可能缺 CRUD",
                   "确认这个实体靠哪个接口读写")

    # ---- 4. 验收标准是否都有支撑 ----
    if len(acceptance) > len(apis) + len(tasks):
        report.add("info", "CON-005", "acceptance",
                   f"{len(acceptance)} 条验收标准，但只有 {len(apis)} 接口 + {len(tasks)} 任务支撑",
                   "确认每条验收标准都有实现手段")

    # ---- 5. 非目标是否被误实现 ----
    for ng in (prd.get("non_goals") or []):
        text = str(ng)
        keywords = [k for k in re.split(r"[的与和、（）()\s]+", text) if len(k) >= 3]
        for k in keywords:
            if k in api_text:
                report.add("warn", "CON-006", f"非目标「{text[:20]}」",
                           f"接口里出现了关键词「{k}」，可能实现了不该做的功能")
                break


def check_exec_internal(ex: dict, report: Report) -> None:
    """落地包内部的自洽性。"""
    tasks = ex.get("tasks") or []
    apis = ex.get("api_spec") or []
    samples = ex.get("code_samples") or []
    tree = ex.get("file_tree") or []

    if not tasks:
        report.add("error", "EXEC-001", "tasks", "没有任务拆解")

    # 任务依赖必须指向存在的任务
    titles = {(t.get("title") or "").strip() for t in tasks}
    dangling = []
    for t in tasks:
        dep = (t.get("depends") or "").strip()
        if dep and dep not in titles and dep not in ("无", "-", "none", "None", "—"):
            dangling.append((t.get("title") or "", dep))
    if dangling:
        # 用 warn：依赖名常见于"模型写了相近但不完全一致的标题"，
        # 研发看图时能自己判断，不构成阻塞
        sample = "；".join(f"「{a[:18]}」→「{b[:22]}」" for a, b in dangling[:3])
        report.add("warn", "EXEC-002", "tasks",
                   f"{len(dangling)} 条任务的依赖名与实际任务标题不一致：{sample}",
                   "核对依赖关系；若为标题截断导致可忽略")

    # 代码骨架的路径必须出现在目录结构里
    if tree and samples:
        tree_text = "\n".join(str(t) for t in tree)
        for s in samples:
            path = (s.get("path") or "").replace("\\", "/")
            if path and path not in tree_text:
                # 检查目录是否在
                parent = "/".join(path.split("/")[:-1])
                if parent and parent not in tree_text:
                    report.add("warn", "EXEC-003", f"代码骨架 `{path}`",
                               "路径不在 file_tree 里，研发可能放错位置")

    # 代码骨架的依赖是否声明
    if samples:
        imports = set()
        for s in samples:
            code = s.get("code") or ""
            for m in re.finditer(r"^\s*(?:from|import)\s+([a-zA-Z_][\w]*)", code, re.M):
                mod = m.group(1)
                if mod not in ("os", "sys", "json", "re", "typing", "datetime",
                               "pathlib", "collections", "dataclasses", "enum",
                               "asyncio", "time", "hashlib", "uuid"):
                    imports.add(mod)
        # 常见框架不算问题
        known = {"fastapi", "uvicorn", "httpx", "pydantic", "psycopg", "redis",
                 "celery", "sqlalchemy", "numpy", "torch", "transformers"}
        third_party = imports - known
        if third_party:
            report.add("warn", "EXEC-004", "code_samples",
                       f"代码骨架引用了未声明依赖：{', '.join(sorted(third_party))}",
                       "在落地包里补充 requirements.txt 或改用标准库")


def check_all(prd: dict, ex: dict) -> Report:
    """跑全部检查（同步版，只用字符串匹配）。

    需要语义匹配时用 verify_async()。
    """
    r = Report()
    check_prd(prd, r)
    if ex:
        check_exec_internal(ex, r)
        check_consistency(prd, ex, r)
    return r


async def verify_async(prd: dict, ex: dict, vectors=None) -> Report:
    """带语义匹配的完整检查。

    流程：
    1. 先用向量把「P0 功能名」和「接口+任务」做语义对齐，结果放 _sem_cache
    2. 再跑同步规则检查（此时会优先读语义结果）
    3. 最后跑纯规则项（PRD 自身完整性、落地包内部一致性）

    vectors 为 None 时退化为纯字符串匹配（向量服务不可用也能工作）。
    """
    global _sem_cache
    _sem_cache = {}

    if vectors is not None and ex:
        try:
            # 构造候选池：接口的 路径+请求+响应，以及任务标题
            api_items = []
            for a in (ex.get("api_spec") or []):
                label = f"{a.get('method','')} {a.get('path','')} {a.get('req','')[:40]}"
                api_items.append(label.strip())
            task_items = [(t.get("title") or "").strip() for t in (ex.get("tasks") or [])]
            candidates = [c for c in api_items + task_items if c]

            if candidates:
                # P0 功能的覆盖判定
                feats = [
                    f.get("name", "").strip()
                    for f in (prd.get("mvp_features") or [])
                    if f.get("priority") == "P0" and f.get("name")
                ]
                matched = await vectors.match_many(feats, candidates, threshold=0.0)
                for name in feats:
                    hits = matched.get(name) or []
                    if hits:
                        best = hits[0]
                        _sem_cache[name] = (
                            best["score"] >= 0.60,
                            best["score"],
                            best["text"],
                        )
                    else:
                        _sem_cache[name] = (False, 0.0, "")

                # 数据实体 → 接口的覆盖判定
                for c in (prd.get("data_contract") or []):
                    entity = (c.get("entity") or "").strip()
                    if not entity or not api_items:
                        continue
                    em = await vectors.match_many([entity], api_items, threshold=0.0)
                    hits = em.get(entity) or []
                    if hits:
                        best = hits[0]
                        _sem_cache[f"entity::{entity}"] = (
                            best["score"] >= 0.55,
                            best["score"],
                            best["text"],
                        )
        except Exception as e:  # noqa: BLE001
            print(f"[verify] 语义匹配失败，退回字符串匹配：{type(e).__name__}: {e}")
            _sem_cache = {}

    return check_all(prd, ex)
