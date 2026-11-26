"""重建全部向量（换 embedding 模型后必须跑一次）。

用法：
    E:\\anaconda\\python.exe scripts\\reindex_vectors.py
"""
from __future__ import annotations

import asyncio
import sys
import time

sys.path.insert(0, ".")

from app.config import settings  # noqa: E402
from app.store_pg import PgStore  # noqa: E402
from app.vector_service import VectorService  # noqa: E402


async def main() -> int:
    with PgStore(settings.PG_DSN) as s:
        vs = VectorService(s)
        print(f"vector_ready={vs.ready()} dim={s.vector_dim} model={settings.EMBED_MODEL}")
        if not vs.ready():
            print("向量服务未就绪，退出")
            return 1

        with s.cursor() as cur:
            cur.execute("SELECT id, title, idea FROM projects ORDER BY created_at")
            rows = [dict(r) for r in cur.fetchall()]
        print(f"项目数: {len(rows)}")

        t0 = time.time()
        total_mem = 0
        for r in rows:
            n = await vs.index_project_memories(r["id"])
            total_mem += n
            if n:
                print(f"  {r['id']} 记忆向量 +{n}")
        print(f"记忆向量合计: {total_mem}（{time.time() - t0:.1f}s）")

        t1 = time.time()
        n_hits = await vs.index_search_results(since_minutes=60 * 24 * 60)
        print(f"检索结果向量: {n_hits}（{time.time() - t1:.1f}s）")

        # 话题基线用新模型重算（旧基线是上一个模型的空间，不可比）
        for r in rows:
            base = f"{r['title']}。{r['idea']}"[:500]
            await vs.update_topic(r["id"], base)
        print(f"话题基线已重置")

        print("最终统计:", s.vector_stats())
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
