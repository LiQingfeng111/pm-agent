"""实测：库内检索到底有没有用？

用户的质疑：
「从这里看是不是维护那个库内东西压根没啥用啊；
我们直接根据任务 RAG 检索然后存入库内放入上下文算了」

要回答的问题：
1. 库内召回的结果，和外部实时检索的结果，重叠多少？
2. 库内独有的结果，质量如何？（是不是全是旧垃圾）
3. 如果去掉库内，只用外部实时检索，会不会更差？

用真实主题测，每个主题模拟一次方案生成时的检索。
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from app import hybrid, search
from app.config import settings
from app.store_pg import PgStore

# 模拟真实产品主题
TOPICS = [
    "宠物医院预约挂号系统",
    "合同审查风险条款",
    "设备扫码巡检",
    "工单分诊派单",
    "连锁奶茶店保质期管理",
]


async def probe(store: PgStore, topic: str) -> dict:
    """对一个主题分别跑库内和库外，看各自返回什么。"""
    # 库内（双路召回）
    lib = []
    try:
        lib = await hybrid.hybrid_search_hits(store, topic, top_k=8, pool=20)
    except Exception as e:  # noqa: BLE001
        print(f"  库内失败: {e}")

    # 库外（网页 + GitHub，不走库）
    q = topic
    web_batch, gh_batch = await asyncio.gather(
        search.search(q, 8),
        __import__("app.github", fromlist=["github"]).search_repos(q, 5),
    )
    ext = list(gh_batch) + list(web_batch)

    lib_urls = {x.get("url") for x in lib if x.get("url")}
    ext_urls = {x.get("url") for x in ext if x.get("url")}
    overlap = lib_urls & ext_urls

    return {
        "topic": topic,
        "lib": lib,
        "ext": ext,
        "lib_only": [x for x in lib if x.get("url") not in ext_urls],
        "overlap": overlap,
    }


def show(label: str, items: list[dict], n: int = 5) -> None:
    print(f"    {label} ({len(items)} 条):")
    for x in items[:n]:
        src = x.get("source", "?")
        tag = {"lib": "库", "github": "GH", "web": "网",
               "bing": "bing", "360": "360"}.get(src, src)
        sim = x.get("sim")
        sim_s = f"{sim:.3f}" if sim else "  -  "
        print(f"      [{tag:4}] {sim_s}  {(x.get('title') or '')[:44]}")


async def main() -> int:
    with PgStore(settings.PG_DSN) as store:
        print("=" * 82)
        print("库内 vs 库外 贡献对比")
        print("=" * 82)

        stats = []
        for topic in TOPICS:
            print(f"\n【{topic}】")
            r = await probe(store, topic)
            stats.append(r)
            show("库内独有（外部没有的）", r["lib_only"], 4)
            show("两边都有的", [x for x in r["lib"] if x.get("url") in r["overlap"]], 3)
            print(f"    重叠: {len(r['overlap'])} 条  "
                  f"库内独有: {len(r['lib_only'])} 条  "
                  f"库内总数: {len(r['lib'])} 条")

        # 汇总
        print("\n" + "=" * 82)
        print("汇总")
        print("=" * 82)
        total_lib = sum(len(r["lib"]) for r in stats)
        total_lib_only = sum(len(r["lib_only"]) for r in stats)
        print(f"库内总召回: {total_lib} 条")
        print(f"库内独有:   {total_lib_only} 条 "
              f"({total_lib_only*100//max(total_lib,1)}%)")
        print(f"和外部重叠: {sum(len(r['overlap']) for r in stats)} 条")

        # 库内独有的那些，看质量
        print("\n库内独有的结果质量抽样：")
        all_lib_only = [x for r in stats for x in r["lib_only"]]
        sims = [x.get("sim") for x in all_lib_only if x.get("sim")]
        if sims:
            avg = sum(sims) / len(sims)
            print(f"  平均语义相似度: {avg:.3f}")
            print(f"  最高: {max(sims):.3f}  最低: {min(sims):.3f}")
            print(f"  ≥0.65（高相关）: {sum(1 for s in sims if s >= 0.65)} 条")
            print(f"  <0.55（勉强相关）: {sum(1 for s in sims if s < 0.55)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
