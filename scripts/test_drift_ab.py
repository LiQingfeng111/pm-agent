"""实测：向量相似度提示对模型话题判断有没有帮助？

问题背景：
系统会把「本轮说法与核心需求的向量相似度」作为提示喂给模型，
让它辅助判断 topic_conflict。但昨天实测发现这个分数分不开两类：

    同话题补充   0.563 / 0.607 / 0.722
    换话题       0.557 / 0.630
    分界带 -0.068（重叠）

那就产生一个真问题：这个提示到底是帮助还是干扰？
如果模型本来就能从对话历史判断出来，给个噪声数字反而可能误导。

本脚本做 A/B 对比：
  A 组：带向量提示
  B 组：不带向量提示
看哪组判断更准。
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from app import prompts
from app.llm import LLMError, llm

# 测试用例：(基线需求, 本轮输入, 正确答案)
CASES = [
    # 换话题类
    ("做一个术语一致的英文技术文档翻译 Agent，输出中文 Markdown",
     "算了，我改主意了，做一个客服工单自动分诊派单系统", True),
    ("做一个术语一致的英文技术文档翻译 Agent，输出中文 Markdown",
     "换个方向吧，我想做一个会议纪要 Agent，把录音转成待办", True),
    ("做一个给法务用的采购合同风险审查工具",
     "不对不对，我要做的是员工考勤打卡系统", True),
    ("做一个电商商品详情页文案生成器",
     "重新想了一下，还是做毕业论文格式检查吧", True),

    # 同话题补充类
    ("做一个术语一致的英文技术文档翻译 Agent，输出中文 Markdown",
     "补充一下：我们每周处理 200 篇文档，术语表有专人维护", False),
    ("做一个术语一致的英文技术文档翻译 Agent，输出中文 Markdown",
     "要求译完后 Markdown 格式完全保留，代码块不能改", False),
    ("做一个给法务用的采购合同风险审查工具",
     "预算大概 20 万，三个月内要上线", False),
    ("做一个电商商品详情页文案生成器",
     "要同时适配淘宝和京东两个平台的规范", False),

    # 边界情况：相关但确实是新产品
    ("做一个给法务用的采购合同风险审查工具",
     "另外还想做一个员工考勤打卡系统，两个都要", True),
]


async def judge(base: str, text: str, with_hint: bool, sim: float | None) -> bool | None:
    """调模型做话题判断，返回它给的 topic_conflict。"""
    hint = ""
    if with_hint and sim is not None:
        hint = (
            f"\n\n【系统提示·仅供参考】本轮说法与此前核心需求"
            f"「{base[:60]}」的向量相似度为 {sim:.3f}。"
            "\n注意：这个分数对中文短句区分度很低 ——"
            "实测同话题补充（0.56~0.72）与换话题（0.56~0.63）区间重叠，"
            "不能单凭它判定是否换话题。"
            "请你结合对话上下文自己判断：用户是在补充原需求，还是真的换了产品。"
        )

    user = f"""产品原始想法：{base}

用户本轮说的话：{text}{hint}

请判断：用户这句话是在补充原需求，还是换了方向做另一个产品？

只输出 JSON：
{{"topic_conflict": true 或 false, "reason": "一句话理由"}}"""

    try:
        data = await llm.chat_json(
            prompts.DISCOVERY_SYSTEM, user, temperature=0.2, max_tokens=800
        )
        v = data.get("topic_conflict")
        return bool(v) if v is not None else None
    except LLMError as e:
        print(f"    LLM 失败: {e}")
        return None


async def main() -> int:
    from app import embed
    from app.config import settings
    from app.store_pg import PgStore

    print("=" * 76)
    print("A/B 测试：向量相似度提示是否帮助模型判断话题冲突")
    print("=" * 76)

    # 先算每条的相似度（模拟系统里的 topic_similarity）
    sims: list[float] = []
    for base, text, _ in CASES:
        v = await embed.embed([base, text])
        if v and len(v) == 2:
            sims.append(sum(a * b for a, b in zip(v[0], v[1])))
        else:
            sims.append(0.0)

    results = {"with_hint": [], "no_hint": []}

    print(f"\n{'基线需求':<30} {'本轮输入':<26} {'相似度':>6} {'正确':>4}")
    print("-" * 76)
    for (base, text, expect), sim in zip(CASES, sims):
        print(f"{base[:28]:<30} {text[:24]:<26} {sim:>6.3f} {str(expect):>4}")

    print("\n跑 A/B 对比…")
    for i, ((base, text, expect), sim) in enumerate(zip(CASES, sims), 1):
        print(f"\n[{i}] {text[:40]}")
        for label, with_hint in (("带提示", True), ("不带提示", False)):
            got = await judge(base, text, with_hint, sim)
            hit = (got == expect) if got is not None else None
            results["with_hint" if with_hint else "no_hint"].append(hit)
            mark = "✓" if hit else ("?" if hit is None else "✗")
            print(f"    {label}: 判={got} 应为={expect} {mark}")

    print()
    print("=" * 76)
    a = results["with_hint"]
    b = results["no_hint"]
    acc_a = sum(1 for x in a if x) / len(a) if a else 0
    acc_b = sum(1 for x in b if x) / len(b) if b else 0
    print(f"带向量提示准确率:   {acc_a*100:.0f}%  ({sum(1 for x in a if x)}/{len(a)})")
    print(f"不带向量提示准确率: {acc_b*100:.0f}%  ({sum(1 for x in b if x)}/{len(b)})")
    print()
    if acc_a > acc_b:
        print("→ 提示有帮助，保留")
    elif acc_a < acc_b:
        print("→ 提示反而干扰，应该去掉")
    else:
        print("→ 两者相同，提示无影响（可以去掉以简化）")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
