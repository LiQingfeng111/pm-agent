"""验证混合检索：对比单路 vs RRF 融合的召回质量。"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from app import hybrid
from app.config import settings
from app.store_pg import PgStore

QUERIES = [
    "工单分诊",
    "pgvector 安装",
    "langgraph",
    "Agent 上下文管理",
    "翻译 术语表",
    "客服 自动化",
]


async def main() -> int:
    with PgStore(settings.PG_DSN) as store:
        print(f"{'查询':<18} {'语义':>4} {'关键词':>5} {'融合':>4} {'双路命中':>8}")
        print("=" * 60)

        for q in QUERIES:
            sem = []
            try:
                from app import embed

                vecs = await embed.embed([q])
                if vecs:
                    sem = store.search_hits_semantic(
                        settings.EMBED_MODEL, vecs[0], limit=20, min_score=0.0
                    )
            except Exception:  # noqa: BLE001
                pass
            kw = store.search_hits_keyword(q, limit=20)
            fused = await hybrid.hybrid_search_hits(store, q, top_k=8, pool=20)

            both = sum(1 for h in fused if h.get("from") == "sem+kw")
            print(f"{q:<18} {len(sem):>4} {len(kw):>5} {len(fused):>4} {both:>8}")

        print()
        print("=" * 60)
        print("Top-5 明细（看相关性是否合理）")
        print("=" * 60)
        for q in QUERIES[:3]:
            fused = await hybrid.hybrid_search_hits(store, q, top_k=5, pool=20)
            print(f"\n查询「{q}」")
            for i, h in enumerate(fused, 1):
                print(f"  {i}. [{h.get('from'):<6} RRF={h.get('rrf_score', 0):.4f}] "
                      f"{(h.get('title') or '')[:42]}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
