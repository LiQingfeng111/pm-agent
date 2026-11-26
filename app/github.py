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


async def search_repos(query: str, limit: int = 5) -> list[dict]:
    """按相关度搜仓库；失败或查询无法转译时返回 []（调用方降级到普通搜索）。"""
    q = to_repo_query(query)
    if not q:
        # 中文全部没命中词表：不拿中文硬搜，GitHub 会返回一堆无关仓库
        return []
    if _is_limited():
        return []
    # 词表映射出的词可能很多，GitHub 对多词查询是 AND 语义，词越多结果越少。
    # 只用前 3 个核心词，兼顾召回与精度。
    q = " ".join(q.split()[:3])
    key = f"repo:{q}:{limit}"
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]

    params = {
        "q": q,
        "sort": "stars",
        "order": "desc",
        "per_page": str(max(limit, 1) * 3),
    }
    out: list[dict] = []
    try:
        async with httpx.AsyncClient(timeout=settings.SEARCH_TIMEOUT, trust_env=False) as c:
            r = await c.get(f"{API}/search/repositories", params=params, headers=_headers())
            if r.status_code == 200:
                data = r.json()
                tokens = {t.lower() for t in q.split() if len(t) > 2}
                for item in data.get("items") or []:
                    repo = _parse_repo(item)
                    hay = " ".join([
                        item.get("full_name") or "",
                        item.get("description") or "",
                        " ".join(item.get("topics") or []),
                    ]).lower()
                    # 相关性闸门：命中词数要达到一半以上。
                    # 只命中一个泛词（如 "ai" "agent"）会把一堆高星无关仓库带进来。
                    hit_n = sum(1 for t in tokens if t in hay)
                    if tokens and hit_n < max(1, len(tokens) // 2 + len(tokens) % 2):
                        continue
                    out.append(repo)
                    if len(out) >= limit:
                        break
            elif r.status_code in (403, 429):
                _mark_limited()
                print("[github] 触发限流，60 分钟内跳过（可配 PM_GITHUB_TOKEN 提高额度）")
    except Exception as e:  # noqa: BLE001
        print(f"[github] 检索失败：{type(e).__name__}: {e}")

    _cache[key] = (time.time(), out)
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
    return " ".join(picked[:6])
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
