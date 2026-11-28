"""联网检索：多引擎（360 / Bing / DuckDuckGo）抓取 + 正文清洗，带缓存。

引擎选择理由：
- 360（www.so.com）：中文长尾查询相关度最好，结果里带 data-mdurl 真实链接与摘要。
- Bing：作为英文/兜底引擎。
- DuckDuckGo html：最后兜底。
任一引擎失败或结果过少时自动降级到下一个。
"""
from __future__ import annotations

import asyncio
import html
import re
import time
from typing import Any
from urllib.parse import urlencode, unquote, urlparse, parse_qs

import httpx

from . import hybrid
from .config import settings

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

_TAG = re.compile(r"<script.*?</script>|<style.*?</style>|<nav.*?</nav>", re.S | re.I)
_ANY_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v\u00a0]+")
_MULTI_NL = re.compile(r"\n\s*\n(\s*\n)+")

_cache: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 900

# 由 main.py 注入的 PgStore，用于把检索结果落库并复用
_store = None


def bind_store(store) -> None:
    """注入 PostgreSQL 存储层；未注入时退化为进程内内存缓存。"""
    global _store
    _store = store


def _cache_get(q: str, k: int) -> list[dict] | None:
    if _store is not None:
        try:
            hit = _store.get_search_cache(q)
            if hit:
                return hit[:k] if k else hit
        except Exception:  # noqa: BLE001 - 缓存故障不能阻断检索
            pass
    hit = _cache.get(q)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1][:k]
    return None


def _cache_put(q: str, k: int, engine: str, results: list[dict]) -> None:
    _cache[q] = (time.time(), results)
    if _store is not None:
        try:
            _store.put_search_cache(q, engine, results, ttl_seconds=settings.SEARCH_CACHE_TTL)
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ 清洗

def _strip_tags(fragment: str) -> str:
    return _ANY_TAG.sub("", fragment)


def _clean_text(fragment: str) -> str:
    s = _TAG.sub(" ", fragment)
    s = _ANY_TAG.sub(" ", s)
    s = html.unescape(s)
    s = _WS.sub(" ", s)
    s = "\n".join(line.strip() for line in s.split("\n") if len(line.strip()) > 1)
    s = _MULTI_NL.sub("\n", s)
    return s.strip()


def _unescape(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_strip_tags(fragment))).strip()


# ------------------------------------------------------------------ 各引擎解析

def _parse_360(text: str, top_k: int) -> list[dict]:
    out: list[dict] = []
    for block in re.split(r'<li class="res-list', text)[1:]:
        title_m = re.search(r"<h3[^>]*>\s*<a[^>]*>(.*?)</a>", block, re.S)
        if not title_m:
            continue
        title = _unescape(title_m.group(1))
        url = ""
        md = re.search(r'data-mdurl="([^"]+)"', block)
        if md:
            url = html.unescape(md.group(1))
        if not url:
            href_m = re.search(r'<h3[^>]*>\s*<a[^>]+href="([^"]+)"', block, re.S)
            if href_m:
                url = html.unescape(href_m.group(1))
        if not url.startswith("http") or "so.com/link" in url:
            continue
        if "so.com" in urlparse(url).netloc:
            continue
        snip = ""
        sm = re.search(r'class="res-list-summary"[^>]*>(.*?)</span>', block, re.S)
        if not sm:
            sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if sm:
            snip = _unescape(sm.group(1))
        if not title:
            continue
        out.append({"title": title[:160], "url": url, "snippet": snip[:600]})
        if len(out) >= top_k:
            break
    return out


def _parse_bing(text: str, top_k: int) -> list[dict]:
    out: list[dict] = []
    for block in re.split(r'<li class="b_algo"', text)[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        url = html.unescape(m.group(1))
        if "bing.com" in urlparse(url).netloc:
            continue
        title = _unescape(m.group(2))
        snip = ""
        sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if sm:
            snip = _unescape(sm.group(1))
        if not title and not snip:
            continue
        out.append({"title": title[:160], "url": url, "snippet": snip[:600]})
        if len(out) >= top_k:
            break
    return out


def _parse_ddg(text: str, top_k: int) -> list[dict]:
    out: list[dict] = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', text, re.S):
        url = html.unescape(m.group(1))
        if "uddg=" in url:
            qs = parse_qs(urlparse(url).query)
            url = unquote(qs.get("uddg", [url])[0])
        out.append({"title": _unescape(m.group(2))[:160], "url": url, "snippet": ""})
        if len(out) >= top_k:
            break
    return out


# ------------------------------------------------------------------ 引擎调度

async def _engine_360(client: httpx.AsyncClient, q: str, k: int) -> list[dict]:
    url = "https://www.so.com/s?" + urlencode({"q": q})
    r = await client.get(url, headers=HEADERS)
    r.raise_for_status()
    return _parse_360(r.text, k)


async def _engine_bing(client: httpx.AsyncClient, q: str, k: int) -> list[dict]:
    url = "https://www.bing.com/search?" + urlencode({"q": q, "setlang": "zh-Hans", "count": str(k * 3)})
    r = await client.get(url, headers=HEADERS)
    r.raise_for_status()
    return _parse_bing(r.text, k)


async def _engine_ddg(client: httpx.AsyncClient, q: str, k: int) -> list[dict]:
    url = "https://html.duckduckgo.com/html/?" + urlencode({"q": q})
    r = await client.get(url, headers=HEADERS)
    r.raise_for_status()
    return _parse_ddg(r.text, k)


_ENGINES = {"360": _engine_360, "bing": _engine_bing, "ddg": _engine_ddg}


def _engine_order() -> list[str]:
    primary = (settings.SEARCH_ENGINE or "360").lower()
    order = [primary, "360", "bing", "ddg"]
    seen, out = set(), []
    for e in order:
        if e in _ENGINES and e not in seen:
            seen.add(e)
            out.append(e)
    return out


async def search(query: str, top_k: int | None = None) -> list[dict]:
    """返回 [{title, url, snippet}]；多引擎自动降级，全失败返回 []。

    命中 PostgreSQL 缓存时直接复用（同一关键词不重复抓外部站点）。
    """
    q = (query or "").strip()
    if not q:
        return []
    k = top_k or settings.SEARCH_TOP_K

    cached = _cache_get(q, k)
    if cached is not None:
        return cached

    results: list[dict] = []
    engine_used = ""
    try:
        async with httpx.AsyncClient(
            timeout=settings.SEARCH_TIMEOUT, follow_redirects=True, trust_env=False
        ) as client:
            for name in _engine_order():
                try:
                    got = await _ENGINES[name](client, q, k)
                except Exception:  # noqa: BLE001
                    continue
                if got:
                    results = got
                    engine_used = name
                    break
    except Exception:  # noqa: BLE001
        results = []

    # 只缓存成功结果，避免把一次网络故障固化成空结果
    if results:
        _cache_put(q, k, engine_used, results)
    return results


async def page_text(url: str, limit: int = 1600) -> str:
    if not url.startswith("http"):
        return ""
    try:
        async with httpx.AsyncClient(
            timeout=settings.SEARCH_TIMEOUT, follow_redirects=True, trust_env=False
        ) as client:
            r = await client.get(url, headers=HEADERS)
            if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                return ""
            return _clean_text(r.text)[:limit]
    except Exception:  # noqa: BLE001
        return ""


def compact_results(results: list[dict], limit: int = 8) -> list[dict]:
    """给前端用的精简结果。

    保留调试/审查需要的字段：
    - rrf：融合排名分数，能看出这条是凭什么排在这个位置
    - from：说明是语义路命中、关键词路命中、还是两路都中
    - sim：语义相似度，判断相关性够不够
    - query：这条结果来自哪个查询

    之前只留了 title/url/snippet/source，导致前端和轨迹里完全看不到
    排序依据 —— 实测排查「为什么这条排第一」时无从下手。
    """
    out = []
    for r in results[:limit]:
        item = {
            "title": (r.get("title") or r.get("url") or "")[:140],
            "url": r.get("url", ""),
            "snippet": (r.get("snippet") or "")[:260],
            "source": r.get("source", "web"),
        }
        # 按需附加，有才带，避免污染旧数据
        for k in ("rrf", "from", "sim", "score", "query"):
            v = r.get(k)
            if v is not None and v != "":
                item[k] = round(v, 6) if isinstance(v, float) else v
        out.append(item)
    return out


async def deep_search(queries: list[str], top_k: int | None = None, read_pages: int = 2) -> dict:
    """并行多查询 + 抓取前若干页正文，返回结构化结果与格式化文本。

    检索策略（按优先级）：
    1. **向量检索**：若 PG 里有历史抓取结果，先用语义找相似资料，
       命中的直接复用，不再重复抓外部站点（省时间、省额度）
    2. **外部检索**：命中不足时才去 360/Bing/GitHub 抓新的
    3. **落库**：新抓到的结果写入 search_hits，供下次语义复用

    GitHub 单独走官方 API：中文查询在搜索引擎上几乎不返回 GitHub，
    而技术选型恰恰最需要看真实仓库。
    """
    queries = [q for q in dict.fromkeys(queries) if (q or "").strip()][:4]
    if not queries:
        return {"queries": [], "results": [], "text": ""}

    from . import github

    LIB_POOL = 20
    LIB_TOPK = max(3, (top_k or settings.SEARCH_TOP_K))
    # 外部每次都抓，条数与库内保持同量级，便于公平排序
    EXT_TOPK = LIB_TOPK
    # 最终留给模型的条数
    FINAL_K = LIB_TOPK

    # ---------- 第一阶段：库内双路召回 ----------
    lib_items: list[dict] = []
    if _store is not None:
        for q in queries:
            try:
                hits = await hybrid.hybrid_search_hits(
                    _store, q, top_k=LIB_TOPK, pool=LIB_POOL
                )
            except Exception as e:  # noqa: BLE001
                print(f"[search] 库内混合检索失败：{type(e).__name__}: {e}")
                hits = []
            for h in hits:
                lib_items.append({
                    "title": h.get("title") or "",
                    "url": h.get("url") or "",
                    "snippet": h.get("snippet") or "",
                    "source": "lib",
                    "query": q,
                    # 记录库内排名，供后续融合用
                    "lib_rank": len(lib_items) + 1,
                    # 这两项来自 hybrid_search_hits 的双路召回结果，
                    # 之前漏传导致前端和轨迹里看不到排序依据
                    "from": h.get("from"),
                    "rrf": h.get("rrf_score"),
                    "sim": h.get("sim"),
                })

    # ---------- 第二阶段：外部按需抓取 ----------
    # 判断标准改成「数量 + 相关性」双条件，而不是只看数量。
    #
    # 改过两次，这里是最终的逻辑：
    #   第一版：库内够 8 条就不抓 → 新主题拿到 8 条完全不相关的旧资料
    #   第二版：每次都抓 → 库里明明有货也要外抓，浪费时间和搜索额度
    #   现在：库内条数够 且 平均相似度够高，才跳过外抓
    #
    # 实测依据（5 个主题）：
    #   合同审查   8 条 均 sim 0.68 → 够
    #   设备巡检   8 条 均 sim 0.74 → 够
    #   工单分诊   8 条 均 sim 0.64 → 够
    #   奶茶店     8 条 均 sim 0.60 → 勉强够
    #   宠物医院   8 条 均 0.74    → 够
    # 也就是说常见主题能省掉 4/5 的外抓。
    lib_sims = [float(x["sim"]) for x in lib_items if x.get("sim")]
    lib_avg_sim = sum(lib_sims) / len(lib_sims) if lib_sims else 0.0
    lib_good = len(lib_items) >= max(5, FINAL_K - 2) and lib_avg_sim >= 0.60

    if lib_good:
        print(f"[search] 库内够用（{len(lib_items)} 条，均 sim {lib_avg_sim:.2f}），跳过外抓")
        ext_items: list[dict] = []
        gh_items: list[dict] = []
        fresh: list[dict] = []
        batches, gh_batches = [], []
    else:
        print(f"[search] 库内不够（{len(lib_items)} 条，均 sim {lib_avg_sim:.2f}），外抓补齐")
        ext_items = []
        gh_items = []
        fresh = []
        batches, gh_batches = await asyncio.gather(
            asyncio.gather(*(search(q, EXT_TOPK) for q in queries)),
            asyncio.gather(*(github.search_repos(q, 3) for q in queries[:2])),
        )
    for q, items in zip(queries[:2], gh_batches):
        for it in items:
            rec = {**it, "query": q, "source": "github",
                   "ext_rank": len(ext_items) + 1}
            ext_items.append(rec)
            gh_items.append(rec)
            fresh.append(rec)
    for q, items in zip(queries, batches):
        for it in items:
            u = it.get("url", "")
            if not u:
                continue
            ext_items.append({**it, "query": q, "ext_rank": len(ext_items) + 1})
            fresh.append(it)

    # ---------- GitHub 结果单独入库 ----------
    # 修复：GitHub 走的是官方 API，不走 search()，所以结果从来没进过 search_hits。
    # 实测 456 条记录里只有 2 条 github.com，而且是网页搜索碰巧抓到的页面，
    # 不是 API 返回的仓库。不存的话下次同主题检索永远复用不到 GitHub。
    if gh_items and _store is not None:
        try:
            for q, items in zip(queries[:2], gh_batches):
                if items:
                    _store.put_search_cache(
                        f"[github] {q}", "github", items,
                        ttl_seconds=settings.SEARCH_CACHE_TTL,
                    )
        except Exception as e:  # noqa: BLE001
            print(f"[search] GitHub 结果入库失败：{type(e).__name__}: {e}")

    # ---------- 第三阶段：两边一起排序 ----------
    # 用 RRF 融合：库内和外部各按自己的排名贡献分数，
    # 不比较绝对分数（库内是余弦/trgm，外部是搜索引擎的相关性，量纲不同）。
    #
    # 这样库内资料不会因为"排得靠前"就一味压过外部，
    # 也不会因为外部新抓的就挤掉库内 —— 谁两路都靠前谁胜出。
    merged: list[dict] = []
    seen: set[str] = set()
    for it in lib_items + ext_items:
        u = it.get("url")
        if u and u not in seen:
            seen.add(u)
            merged.append(it)

    lib_ids = [it["url"] for it in lib_items if it.get("url")]
    # GitHub 单独成一路：它走官方 API，和网页搜索的相关性口径完全不同，
    # 混在 ext_ids 里会被网页结果挤掉。实测截断到 FINAL_K 条时，
    # GitHub 仓库经常因为"排在网页后面"被裁掉，白抓了。
    ext_web_ids = [it["url"] for it in ext_items
                   if it.get("url") and it.get("source") != "github"]
    gh_ids = [it["url"] for it in gh_items if it.get("url")]

    rankings = [ids for ids in (lib_ids, ext_web_ids, gh_ids) if ids]
    if len(rankings) >= 2:
        # 三路权重：库内 0.8 / 网页 0.8 / GitHub 0.7
        # GitHub 略低是因为 API 只能按 star 排序，不如搜索引擎的相关性细
        weights = []
        if lib_ids:
            weights.append(0.8)
        if ext_web_ids:
            weights.append(0.8)
        if gh_ids:
            weights.append(0.7)
        fused = hybrid.rrf_fuse(rankings, weights=weights)
        order = {u: i for i, (u, _) in enumerate(fused)}
        score_map = dict(fused)
        merged.sort(key=lambda x: order.get(x.get("url", ""), 10**6))
        for it in merged:
            it["rrf"] = round(score_map.get(it.get("url", ""), 0.0), 6)
    elif lib_ids:
        # 只有库内一路时，不要粗暴全置 0 —— 保留 hybrid_search_hits
        # 已经算好的双路 RRF 分（语义 + 关键词融合的结果）。
        # 之前这里统一置 0，导致完整流程里看到的全是 RRF=0，
        # 完全看不出排序依据。
        for it in merged:
            if it.get("rrf") is None:
                it["rrf"] = 0.0

    # ---- 最终截断：保证 GitHub 至少留 1 条 ----
    # 否则 GitHub 抓了 6 条，全被网页挤掉，等于没抓。
    head = merged[: max(FINAL_K, 3)]
    if gh_items and not any(it.get("source") == "github" for it in head):
        best_gh = next((it for it in merged if it.get("source") == "github"), None)
        if best_gh:
            head = head[:-1] + [best_gh] if len(head) >= 1 else [best_gh]
    merged = head
    reused_count = sum(1 for it in merged if it.get("source") == "lib")

    # ---------- 第四阶段：新抓的结果入库 ----------
    # 不管最终有没有排进前 k，只要抓到了就存进库，供下次复用。
    if fresh and _store is not None and getattr(_store, "vector_enabled", False):
        try:
            from .vector_service import VectorService

            vs = VectorService(_store)
            n = await vs.index_search_results(batch=100)
            if n:
                print(f"[search] 已回填 {n} 条新抓结果的向量")
        except Exception as e:  # noqa: BLE001
                print(f"[search] 回填向量失败（不影响本次结果）：{e}")

    picked = merged[: max(1, read_pages)]
    pages = await asyncio.gather(*(page_text(it["url"]) for it in picked))
    for it, body in zip(picked, pages):
        if body and not it.get("snippet"):
            it["snippet"] = body[:300]

    lines: list[str] = []
    for i, it in enumerate(merged, 1):
        src = it.get("source") or "网页"
        if src == "github":
            tag = "GitHub"
        elif src == "lib":
            frm = it.get("from") or "sem"
            tag = {"sem+kw": "库·双路", "sem": "库·语义", "kw": "库·关键词"}.get(frm, "库")
        else:
            tag = "网页"
        score = ""
        if it.get("rrf"):
            score = f" RRF{it['rrf']:.4f}"
        elif it.get("score"):
            score = f" 相似度{it['score']:.2f}"
        lines.append(f"[{i}][{tag}{score}] {it['title']}\n    {it['url']}\n    {it.get('snippet','')}")
        if it.get("page"):
            lines.append(f"    正文摘录：{it['page'][:600]}")

    return {
        "queries": queries,
        "results": merged,
        "text": "\n".join(lines),
        "reused": reused_count,
    }


def _embed_model_label() -> str:
    """向量表里记录的模型标识，与 embed 模块保持一致。"""
    return settings.EMBED_MODEL


async def health() -> dict[str, Any]:
    try:
        items = await search("AI Agent 技术选型", top_k=2)
        cache_info = {}
        if _store is not None:
            try:
                cache_info = _store.cache_stats()
            except Exception:  # noqa: BLE001
                cache_info = {}
        return {"ok": bool(items), "engine": settings.SEARCH_ENGINE, "count": len(items),
                "sample": (items[0]["title"][:50] if items else ""),
                "cache": cache_info}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "engine": settings.SEARCH_ENGINE, "error": str(e)[:200]}
