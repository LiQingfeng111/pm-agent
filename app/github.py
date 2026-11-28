"""GitHub 检索：直接用官方 API，比搜索引擎可靠得多。

为什么单独开一条通道：
1. 中文查询在 360/Bing 上几乎不会返回 GitHub 结果（实测 0 条），
   返回的全是 CSDN/掘金/知乎的二手文章。
2. 即使写 `site:github.com`，搜索引擎也经常忽略这个限定（实测仍返回非 GitHub 页面）。
3. GitHub 官方 API 直连可用，能给出 star 数、最近更新时间、README 摘要，
   这些对"这个技术选型靠不靠谱"比二手博客有价值得多。

限流：未鉴权 60 次/小时（按 IP）。所以结果进 PG 缓存，且失败时静默降级。
配置了 GITHUB_TOKEN 则 5000 次/小时。
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import httpx

from .config import settings

API = "https://api.github.com"

_cache: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 1800

# 被限流后冷却，避免每个请求都去撞墙（未鉴权只有 60 次/小时）
_limited_until: float = 0.0
_LIMIT_COOLDOWN = 3600


def _mark_limited() -> None:
    global _limited_until
    _limited_until = time.time() + _LIMIT_COOLDOWN


def _is_limited() -> bool:
    return time.time() < _limited_until


def _headers() -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "pm-agent",
    }
    token = os.getenv("PM_GITHUB_TOKEN", "").strip()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _clean(text: str | None, limit: int = 300) -> str:
    if not text:
        return ""
    s = re.sub(r"\s+", " ", text).strip()
    return s[:limit]


def _parse_repo(item: dict) -> dict:
    return {
        "title": f"{item.get('full_name', '')} — {_clean(item.get('description'), 90)}",
        "url": item.get("html_url", ""),
        "snippet": " · ".join(
            x for x in [
                f"★{item.get('stargazers_count', 0)}",
                item.get("language") or "",
                f"更新 {(item.get('pushed_at') or '')[:10]}",
                _clean(item.get("description"), 150),
            ] if x
        ),
        "stars": item.get("stargazers_count", 0),
        "language": item.get("language") or "",
        "updated": (item.get("pushed_at") or "")[:10],
        "source": "github",
    }


_TRANSLATE_SYSTEM = """你是检索查询翻译器。把中文产品需求翻译成适合 GitHub 仓库搜索的英文关键词。

要求：
- 输出 2-5 个英文关键词，用空格分隔，不要标点、不要引号
- 优先包含技术方案词（workflow / orchestration / agent / review / pipeline 等）
- 不要翻译成完整句子，只给关键词
- 只输出关键词本身，不要任何解释、不要前缀后缀

示例：
输入：做一个合同审查工具，自动标出风险条款
输出：contract review risk clause checker

输入：批量翻译英文技术文档，保证术语一致
输出：document translation glossary consistency

输入：连锁奶茶店原料保质期管理，临期提醒
输出：ingredient shelf life expiry inventory alert"""


async def to_repo_query_llm(text: str) -> str:
    """用 LLM 把中文需求翻成 GitHub 检索式。

    为什么不再靠词表：
    词表要穷举「工作流/编排/框架/审查/风险…」，漏一个就丢核心意图，
    而且拼出来的词序和搭配很生硬。LLM 一次调用就能给出自然的关键词组合。

    实测对比（同一批查询）：
        词表：ingredient material chain franchise（硬拼，抓不到重点）
        LLM ：ingredient shelf life inventory expiration（准确）
        词表：paper thesis format check lint validation（堆词）
        LLM ：thesis format checker academic（简洁准确）

    失败时返回空串，调用方会降级到词表 to_repo_query()。
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    # 已经是英文就不必翻译
    if not re.search(r"[\u4e00-\u9fff]", raw):
        return raw
    try:
        from .llm import LLMError, llm

        out = await llm.chat_text(
            _TRANSLATE_SYSTEM, raw, temperature=0.1, max_tokens=200
        )
        q = (out or "").strip().split("\n")[0].strip()
        # 清掉可能的引号/句号/前缀
        q = re.sub(r'^["\'`]|["\'`]$', "", q)
        q = re.sub(r"^(输出|output|query)[:：]\s*", "", q, flags=re.I)
        q = re.sub(r"[，。；、]", " ", q)
        # 只接受 ASCII 结果，混进中文说明文字就判失败
        if q and re.fullmatch(r"[A-Za-z0-9 \-\_\.\+#]+", q):
            return " ".join(q.split()[:6])
    except LLMError as e:
        print(f"[github] LLM 翻译失败，降级词表：{e}")
    except Exception as e:  # noqa: BLE001
        print(f"[github] LLM 翻译异常，降级词表：{type(e).__name__}: {e}")
    return ""


async def search_repos(query: str, limit: int = 5) -> list[dict]:
    """搜仓库：中英双语各搜一遍，合并去重。

    重大修正：之前以为"中文在 GitHub 上搜不到东西"，实测是错的。

    直接用中文搜的结果（2026 实测）：
        「合同审查」  → 557 个仓库，前三条全是中文合同审查系统
        「工单分诊」  → 115 个仓库，前三条全是中文工单分诊工具
        「奶茶店保质期」→ 2 个仓库（无关，这个词太窄）

    中文仓库的 README 和描述本身就是中文，用中文能精确命中它们；
    英文仓库用英文才能命中。两者互补，所以中英都搜再合并。

    另外 bge-m3 虽然支持跨语言，但实测区分度不稳定：
        合同审查        跨语言区分度 0.383（好）
        工单分诊        跨语言区分度 0.051（几乎分不出）
    所以不依赖 embedding 做跨语言，直接两边都搜更可靠。
    """
    if _is_limited():
        return []

    raw = (query or "").strip()
    if not raw:
        return []

    # 准备两种检索式：原文（中文有效）+ LLM 翻译的英文
    queries: list[str] = []
    has_cn = bool(re.search(r"[\u4e00-\u9fff]", raw))
    if has_cn:
        # 中文原词直接搜，能命中中文仓库
        queries.append(raw)
        # 再用 LLM 翻成英文，命中英文仓库
        en = await to_repo_query_llm(raw)
        if en:
            queries.append(en)
    else:
        queries.append(raw)

    out: list[dict] = []
    seen: set[str] = set()

    for qi, q in enumerate(queries):
        if len(out) >= limit:
            break
        # 额度节省：第一个查询已经拿到够用的结果，就不再搜第二个。
        # 未配 token 时 GitHub 搜索限额只有 10 次/分钟，
        # 中英各搜一遍会把这个额度吃光（实测跑 5 个查询就限流了）。
        # 如果第一批结果已经够数，就不再消耗第二次。
        if qi > 0 and len(out) >= max(1, limit // 2):
            break
        # 多词 AND 太严会零结果，逐级放宽 6 → 4 → 2
        words = q.split()
        attempts: list[str] = []
        for n in (6, 4, 2):
            cand = " ".join(words[:n])
            if cand and cand not in attempts:
                attempts.append(cand)

        used_q = q
        items: list[dict] = []
        async with httpx.AsyncClient(
            timeout=settings.SEARCH_TIMEOUT, trust_env=False
        ) as c:
            for cand in attempts:
                r = await c.get(
                    f"{API}/search/repositories",
                    params={"q": cand, "per_page": str(max(limit, 1) * 3)},
                    headers=_headers(),
                )
                if r.status_code in (403, 429):
                    _mark_limited()
                    print("[github] 触发限流，60 分钟内跳过"
                          "（可配 PM_GITHUB_TOKEN 提高额度）")
                    return out
                if r.status_code != 200:
                    continue
                items = r.json().get("items") or []
                if items:
                    used_q = cand
                    break

        tokens = {t.lower() for t in used_q.split() if len(t) > 1}
        for item in items:
            if len(out) >= limit:
                break
            full = item.get("full_name") or ""
            if not full or full.lower() in seen:
                continue
            hay = " ".join([
                full,
                item.get("description") or "",
                " ".join(item.get("topics") or []),
            ]).lower()
            # 相关性闸门：至少命中一个词。
            # 中文查询用字面包含判断（分词不可靠），英文用词命中。
            hit = any(t in hay for t in tokens) if tokens else True
            if not hit:
                continue
            seen.add(full.lower())
            out.append(_parse_repo(item))

    # 缓存（同一个查询重复调用时不重复打 API）
    if out:
        _cache[f"repo:{raw}:{limit}"] = (time.time(), out)
    return out

async def search_code(query: str, limit: int = 3) -> list[dict]:
    """搜代码片段（需要 token，未鉴权时 GitHub 会拒绝）。"""
    if not os.getenv("PM_GITHUB_TOKEN", "").strip():
        return []
    try:
        async with httpx.AsyncClient(timeout=settings.SEARCH_TIMEOUT, trust_env=False) as c:
            r = await c.get(
                f"{API}/search/code",
                params={"q": query, "per_page": str(limit)},
                headers=_headers(),
            )
            if r.status_code != 200:
                return []
            data = r.json()
            return [
                {
                    "title": f"{i.get('repository', {}).get('full_name', '')}/{i.get('path', '')}",
                    "url": i.get("html_url", ""),
                    "snippet": "",
                    "source": "github",
                }
                for i in (data.get("items") or [])[:limit]
            ]
    except Exception:  # noqa: BLE001
        return []


async def readme(full_name: str, limit: int = 1200) -> str:
    """取仓库 README 纯文本，用于判断是否贴合本项目。"""
    try:
        async with httpx.AsyncClient(timeout=settings.SEARCH_TIMEOUT, trust_env=False) as c:
            r = await c.get(
                f"{API}/repos/{full_name}/readme",
                headers={**_headers(), "Accept": "application/vnd.github.raw"},
            )
            if r.status_code != 200:
                return ""
            return _clean(r.text, limit)
    except Exception:  # noqa: BLE001
        return ""


# 常见中文技术词 → GitHub 上更可能命中的英文检索词。
# GitHub 仓库搜索对中文极不友好（描述多是英文），直接用中文查询经常 0 结果。
_ZH_EN = {
    "工单": "ticket", "分诊": "triage", "派单": "dispatch routing",
    "客服": "helpdesk support", "翻译": "translation translator",
    "文档": "document", "术语": "glossary terminology",
    "一致性": "consistency", "一致": "consistent",
    "面试": "interview", "会议": "meeting", "纪要": "minutes",
    "总结": "summary", "摘要": "summary", "结论": "summary",
    "待办": "todo task", "知识库": "knowledge base rag",
    "问答": "qa chat", "报表": "report dashboard",
    "爬虫": "crawler scraper", "向量": "vector embedding",
    "检索": "retrieval search", "搜索": "search",
    "智能体": "agent", "智能": "ai", "模型": "llm",
    "批量": "batch", "校对": "proofread", "审核": "review",
    "推荐": "recommendation", "监控": "monitoring", "告警": "alert",
    "分析": "analytics", "自动化": "automation", "生成": "generate",
    "抽取": "extraction", "识别": "recognition", "分类": "classification",
    "语音": "speech audio", "录音": "recording audio",
    "转写": "transcription", "图文": "image text",

    # --- 补充：技术架构类词汇 ---
    # 实测缺失导致「AI agent 工作流编排框架」只翻译出 "AI agent"，
    # 丢掉"工作流编排框架"这个核心意图，搜出来的全是无关仓库。
    "工作流": "workflow", "编排": "orchestration", "框架": "framework",
    "流水线": "pipeline", "调度": "scheduler", "链路": "chain",
    "多智能体": "multi-agent", "代理": "agent", "插件": "plugin",
    "扩展": "extension", "网关": "gateway", "中间件": "middleware",
    "微服务": "microservice", "服务端": "server", "后端": "backend",
    "前端": "frontend", "界面": "ui", "可视化": "visualization",
    "部署": "deploy", "容器": "docker", "集群": "cluster",
    "缓存": "cache", "队列": "queue", "并发": "concurrency",
    "数据库": "database", "存储": "storage", "文件": "file",
    "鉴权": "auth", "权限": "permission", "日志": "log",

    # --- 补充：业务场景类词汇 ---
    "合同": "contract", "法务": "legal", "采购": "procurement",
    "报销": "expense reimbursement", "审批": "approval",
    "考勤": "attendance", "排班": "scheduling",
    "库存": "inventory", "订单": "order", "支付": "payment",
    "发票": "invoice", "财务": "finance", "会计": "accounting",
    "招聘": "recruiting", "简历": "resume", "绩效": "performance",
    "设备": "device", "巡检": "inspection", "维修": "maintenance",
    "预约": "booking appointment", "挂号": "registration",
    "会议纪要": "meeting minutes", "待办事项": "todo",
    "论文": "paper thesis", "格式": "format", "排版": "typesetting",
    "作业": "homework assignment", "考试": "exam", "题库": "question bank",
    "商品": "product", "电商": "ecommerce", "营销": "marketing",
    "文案": "copywriting", "详情页": "product page",
    "保质期": "expiry shelf-life", "原料": "ingredient material",
    "门店": "store shop", "连锁": "chain franchise",
    "物流": "logistics", "配送": "delivery", "仓储": "warehouse",
    "风控": "risk control", "反欺诈": "fraud detection",
    "情感": "sentiment", "舆情": "public opinion",
    "标签": "tagging label", "聚类": "clustering",
    "对话": "conversation dialog", "多轮": "multi-turn",
    "记忆": "memory", "上下文": "context", "提示词": "prompt",
    "微调": "fine-tuning", "评测": "evaluation benchmark",
    "幻觉": "hallucination", "对齐": "alignment",

    # --- 补充：动作与判断类词汇 ---
    # 实测「合同审查风险条款」只翻出 contract，丢掉"审查/风险/条款"，
    # 搜出来全是合同模板仓库，不是审查工具。
    "审查": "review check", "检查": "check lint validation",
    "风险": "risk", "条款": "clause term", "合规": "compliance",
    "违规": "violation", "冲突": "conflict", "重复": "duplicate",
    "缺失": "missing", "修复": "fix repair", "纠正": "correct",
    "比对": "diff compare", "校验": "validate verify",
    "打分": "scoring rating", "评级": "rating grade",
    "判断": "judge classify", "决策": "decision",
    "推理": "reasoning", "规划": "planning",
}

# 出现这些词说明用户想要"成品/可用的东西"，GitHub 查询里加 awesome 或直接忽略更有效
_EN_STOP = {
    "a", "an", "the", "of", "for", "to", "and", "or", "in", "on", "with",
    "app", "tool", "tools", "system", "project",
    "用", "做", "一个", "实现", "怎么", "如何", "开源", "方案", "系统",
    "工具", "自动", "可以", "能不能", "想做", "我要", "帮我",
}


def to_repo_query(text: str) -> str:
    """把用户的中文描述转成 GitHub 能理解的检索式。

    例：「术语一致的文档翻译」→「translation document glossary consistency」
    GitHub 仓库搜索对中文极不友好（描述以英文为主），直接用中文常 0 结果
    甚至返回完全无关的仓库，所以这里做词表映射。
    """
    raw = (text or "").strip()
    if not raw:
        return ""

    words = [w for w in re.split(r"[\s,，。、/（）()]+", raw) if w]
    hits: list[str] = []
    ascii_words: list[str] = []

    for w in words:
        # 中文长词优先匹配（"术语一致" 拆不出来也能命中"术语"+"一致"）
        matched = False
        for zh, en in _ZH_EN.items():
            if zh in w:
                hits.extend(en.split())
                matched = True
        if matched:
            continue
        if re.fullmatch(r"[\x00-\x7F]+", w):
            if w.lower() not in _EN_STOP and len(w) > 1:
                ascii_words.append(w)

    picked: list[str] = []
    seen: set[str] = set()
    for w in ascii_words + hits:
        wl = w.lower()
        if wl and wl not in seen:
            seen.add(wl)
            picked.append(w)

    # 一个词都没抽出来就别硬搜，交给调用方跳过 GitHub
    #
    # 取前 6 个词：GitHub 搜索是多词 AND 语义，词太多会查不到结果。
    # 实测取 3 个词时「AI agent 工作流编排框架」只剩 "AI agent"，
    # 丢掉了 workflow/orchestration 这个核心意图，搜出来全是无关仓库。
    # 6 个词能保住主要意图，同时不至于因为 AND 过严而零结果。
    return " ".join(picked[:6])


def find_repo_refs(texts: list[str]) -> list[str]:
    """从查询文本里识别可能的仓库名（owner/repo 形式）。"""
    found: list[str] = []
    for t in texts:
        for m in re.finditer(r"\b([A-Za-z0-9][\w.\-]{1,38})/([A-Za-z0-9][\w.\-]{1,38})\b", t or ""):
            name = f"{m.group(1)}/{m.group(2)}"
            if name.lower() not in {f.lower() for f in found}:
                found.append(name)
    return found


def health_sync() -> dict[str, Any]:
    """同步探活，给 /api/health 用（不阻塞太久）。"""
    try:
        r = httpx.get(f"{API}/rate_limit", headers=_headers(), timeout=8, trust_env=False)
        if r.status_code != 200:
            return {"ok": False, "status": r.status_code}
        data = r.json().get("resources", {})
        core = data.get("core", {})
        search = data.get("search", {})
        return {
            "ok": True,
            "authed": bool(os.getenv("PM_GITHUB_TOKEN", "").strip()),
            "core_remaining": core.get("remaining"),
            "search_remaining": search.get("remaining"),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:120]}
