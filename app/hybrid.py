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

    # --- 按 URL 去重 ---
    # 实测：库里 780 条记录只有 578 个不同 URL，重复率 25%，
    # 同一篇知乎页面因为被 13 个不同查询命中，存了 13 份副本。
    # 这些副本会同时进入候选池，互相挤占 top_k 名额 ——
    # 看起来召回了 8 条，实际有效信息只有 2-3 条。
    #
    # 去重策略：同一 URL 只留语义分最高的那条。
    def dedup(items: list[dict]) -> list[dict]:
        best: dict[str, dict] = {}
        for h in items:
            u = h.get("url") or h.get("title") or ""
            if not u:
                continue
            cur = best.get(u)
            if cur is None or float(h.get("score") or 0) > float(cur.get("score") or 0):
                best[u] = h
        return list(best.values())

    sem = dedup(sem)
    kw = dedup(kw)

    if not sem and not kw:
        return []

    # 单路降级时也要打标记，否则前端和轨迹里看不出这条是怎么来的。
    # 实测踩坑：多查询场景下语义路偶尔失败，走了这里的关键词降级分支，
    # 返回结果缺 from/sim，排查时完全看不出排序依据。
    def _mark(items: list[dict], tag: str) -> list[dict]:
        out = []
        for h in items[:top_k]:
            hh = dict(h)
            hh.setdefault("from", tag)
            if "sim" not in hh and hh.get("score") is not None:
                hh["sim"] = round(float(hh["score"]), 4)
            out.append(hh)
        return out

    if not sem:
        return _mark(kw, "kw")
    if not kw:
        return _mark(sem, "sem")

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

    # ---- 语义门槛：剔除"排名靠前但语义无关"的噪声 ----
    # 实测标定的值：
    #   相关（宠物医院资料）  0.72 ~ 0.79
    #   无关（云雀客服/抖音） 0.48
    #   相关（工单分诊资料）  0.55 ~ 0.59
    #   相关（pgvector 教程） 0.61 ~ 0.71
    #
    # 取 0.52 作为下限：能滤掉 0.48 的噪声，
    # 又不会误杀 0.55 的工单分诊类结果。
    # 关键词命中的条目门槛再降 20%（字面匹配本身就是佐证）。
    sim_map: dict[str, float] = {}
    try:
        if sem:
            sim_map = {key(h): float(h.get("score") or 0) for h in sem}
    except Exception:  # noqa: BLE001
        pass

    SIM_FLOOR = 0.52
    out: list[dict] = []
    dropped = 0
    for uid, score in fused:
        h = dict(by_key.get(uid) or {})
        if not h:
            continue
        # 语义分已知且过低 → 剔除（但因词命中说明有字面匹配，放宽松些）
        sim = sim_map.get(uid, -1.0)
        in_kw = uid in kw_ids
        if sim >= 0 and sim < SIM_FLOOR and not in_kw:
            dropped += 1
            continue
        if sim >= 0 and sim < SIM_FLOOR * 0.8 and in_kw:
            dropped += 1
            continue
        h["rrf_score"] = round(score, 6)
        if sim >= 0:
            h["sim"] = round(sim, 4)
        h["from"] = "sem+kw" if (uid in sem_ids and in_kw) else ("sem" if uid in sem_ids else "kw")
        out.append(h)
        if len(out) >= top_k:
            break

    if dropped:
        print(f"[hybrid] 剔除 {dropped} 条语义无关结果")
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
