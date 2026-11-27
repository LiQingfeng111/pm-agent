"""混合检索：语义 + 关键词双路召回，RRF 融合。

为什么这么设计（实测依据）：
1. 两路召回的 Jaccard 重叠仅 0.043 —— 几乎不重叠，互补性极强
2. 语义路擅长"意思相近但用词不同"，但会把 0.479 分的招聘页当成相关
3. 关键词路擅长精确命中术语（"pgvector""RRF"），但中文短查询常返回空

单路都有明显短板。

为什么用 RRF 而不是分数加权：
- 两路的分数量纲完全不同（余弦 0-1 vs trgm 0-1 但分布不同）
- 加权需要调参，RRF 只用排名，无需归一化
- RRF 是工业界标准做法（Elasticsearch、Vespa 都内置）

为什么不用固定阈值：
用户提出「固定抓 N 条 + RRF 取 topk，不用设阈值」，
这个思路对 —— 阈值在不同查询下的最优值差异很大
（专有名词查询 0.7 就够，宽泛概念 0.4 都嫌高），
用相对排名代替绝对阈值更稳。
"""
from __future__ import annotations

import asyncio
from typing import Any

from .config import settings

# RRF 的平滑常数，业界通用值 60
# 越小则头部排名权重越大，越大则更平均
RRF_K = 60


def rrf_fuse(
    rankings: list[list[str]], k: int = RRF_K, weights: list[float] | None = None
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion：按排名融合多路结果。

    score(doc) = Σ weight_i / (k + rank_i)

    只用排名不用原始分数，因此天然免疫量纲问题。
    """
    if not rankings:
        return []
    ws = weights or [1.0] * len(rankings)
    scores: dict[str, float] = {}
    for ranking, w in zip(rankings, ws):
        for rank, doc in enumerate(ranking, start=1):
            scores[doc] = scores.get(doc, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda x: -x[1])


async def hybrid_search_hits(
    store: Any, query: str, top_k: int = 8, pool: int = 20
) -> list[dict]:
    """双路召回 + RRF 融合，返回融合后的前 top_k 条。

    参数：
    - pool：每路先各取这么多个候选，融合后再截 top_k
      pool 越大召回越全，但计算越多。20 是经验值：
      两路各 20 条，融合后通常有 25-35 个不重复候选，足够挑 8 个。

    返回的每条带 rrf_score 字段，便于排查"为什么这条排前面"。
    """
    if not getattr(store, "vector_enabled", False):
        # 向量不可用时只用关键词路
        kw = store.search_hits_keyword(query, limit=top_k)
        return kw

    # --- 路 1：语义 ---
    sem: list[dict] = []
    try:
        from . import embed

        vecs = await embed.embed([query])
        if vecs:
            # min_score=0.0：不设绝对阈值，靠 RRF 的相对排名筛选
            sem = store.search_hits_semantic(
                settings.EMBED_MODEL, vecs[0], limit=pool, min_score=0.0
            )
    except Exception as e:  # noqa: BLE001
        print(f"[hybrid] 语义路失败，仅用关键词：{type(e).__name__}: {e}")

    # --- 路 2：关键词 ---
    kw: list[dict] = []
    try:
        kw = store.search_hits_keyword(query, limit=pool)
    except Exception as e:  # noqa: BLE001
        print(f"[hybrid] 关键词路失败，仅用语义：{type(e).__name__}: {e}")

    if not sem and not kw:
        return []
    if not sem:
        return kw[:top_k]
    if not kw:
        return sem[:top_k]

    # --- RRF 融合：用 url 作为文档唯一标识 ---
    def key(h: dict) -> str:
        return h.get("url") or h.get("title") or ""

    by_key: dict[str, dict] = {}
    for h in kw + sem:  # 关键词的 title/snippet 通常更完整，先放
        kk = key(h)
        if kk and kk not in by_key:
            by_key[kk] = h

    sem_ids = [key(h) for h in sem if key(h)]
    kw_ids = [key(h) for h in kw if key(h)]

    # 语义路权重略高（0.6 vs 0.4）：
    # 实测语义召回的 top-3 命中率更高，关键词路主要补长尾
    fused = rrf_fuse([sem_ids, kw_ids], weights=[0.6, 0.4])

    out: list[dict] = []
    for uid, score in fused[:top_k]:
        h = dict(by_key.get(uid) or {})
        if not h:
            continue
        h["rrf_score"] = round(score, 6)
        # 标记命中来源，便于调试
        in_sem = uid in sem_ids
        in_kw = uid in kw_ids
        h["from"] = "sem+kw" if (in_sem and in_kw) else ("sem" if in_sem else "kw")
        out.append(h)
    return out


async def rerank_by_embedding(
    query: str, hits: list[dict], top_k: int = 8
) -> list[dict]:
    """可选：用嵌入余弦相似度对混合结果精排。

    这不是标准 reranker（cross-encoder），而是双塔模型的零成本复用：
    同一次 embed 调用可以同时编码 query 和文档，不需要额外模型。

    实测意义：RRF 只看排名，会把"两路都排第 10"的文档排到
    "一路第 1 一路没召回到"的前面，但后者往往更相关。
    用真实相似度再排一次能纠偏。
    """
    if not hits or len(hits) <= top_k:
        return hits

    from . import embed

    texts = [f"{h.get('title') or ''}。{h.get('snippet') or ''}"[:400] for h in hits]
    try:
        vecs = await embed.embed([query] + texts)
    except Exception:  # noqa: BLE001
        return hits[:top_k]
    if not vecs or len(vecs) != len(texts) + 1:
        return hits[:top_k]

    qv = vecs[0]
    scored = []
    for h, dv in zip(hits, vecs[1:]):
        sim = sum(a * b for a, b in zip(qv, dv))
        scored.append((sim, h))
    scored.sort(key=lambda x: -x[0])

    out = []
    for sim, h in scored[:top_k]:
        hh = dict(h)
        hh["sim"] = round(sim, 4)
        out.append(hh)
    return out
