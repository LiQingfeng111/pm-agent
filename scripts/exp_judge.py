"""实验 A：让大模型评估 PRD 与落地包的可执行性。

不要它打"感觉分"，而是给它可验证的任务：
1. 找出落地包里验收标准无法被满足的地方
2. 指出 PRD 与接口/代码骨架之间的矛盾
3. 判断这份方案交给一个初级工程师能否开工

输出结构化结果，便于横向对比不同模型的判断一致性。
"""
from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, ".")

from app.llm import llm


def load(name: str) -> dict:
    # utf-8-sig：PowerShell 的 Set-Content 会写 BOM，普通 utf-8 解析会失败
    with open(f"data/_{name}.json", encoding="utf-8-sig") as f:
        return json.load(f)


JUDGE_SYSTEM = """你是一名有 10 年经验的软件架构师，负责评审技术方案的可执行性。

你的任务不是打分，而是**找到具体的问题**。评审标准：

1. 完整性：PRD 里的每个 P0 功能，是否都有对应的接口和任务？
2. 一致性：接口字段、数据实体、任务依赖之间有无矛盾？
3. 可实现性：验收标准里的每条要求，用给定的技术栈能否实现？有没有互相冲突的？
4. 代码骨架：给出的代码能否直接运行？依赖是否声明？关键逻辑是否缺失？
5. 缺失项：要真正开工，还缺哪些东西？

要求：
- 每条问题必须指出**具体位置**（哪个功能/哪个接口/哪条验收标准）
- 不确定的地方标注 "需要确认"，不要编造
- 不要泛泛而谈"建议加强文档"这类无信息量的话

输出 JSON：
{
  "blockers": [
    {"where": "具体位置", "problem": "什么问题", "impact": "会导致什么后果"}
  ],
  "inconsistencies": [
    {"between": "A 与 B", "detail": "矛盾点"}
  ],
  "missing": ["开工还缺什么"],
  "verdict": "can_start | needs_clarification | not_executable",
  "verdict_reason": "判断依据，必须引用上面的具体问题"
}"""


async def judge(model: str, prd: dict, ex: dict) -> dict:
    # 只给关键部分，避免 prompt 过长
    payload = {
        "prd": {
            "one_liner": prd.get("one_liner"),
            "mvp_features": prd.get("mvp_features"),
            "data_contract": prd.get("data_contract"),
            "metrics": prd.get("metrics"),
            "agent_design": prd.get("agent_design"),
        },
        "exec": {
            "milestones": ex.get("milestones"),
            "tasks": [
                {"title": t.get("title"), "depends": t.get("depends")}
                for t in (ex.get("tasks") or [])
            ],
            "api_spec": ex.get("api_spec"),
            "file_tree": ex.get("file_tree"),
            "acceptance": ex.get("acceptance"),
            "code_summary": [
                {"path": c.get("path"), "note": c.get("note"), "chars": len(c.get("code") or "")}
                for c in (ex.get("code_samples") or [])
            ],
        },
    }

    user = f"""请评审下面这份技术方案。

{json.dumps(payload, ensure_ascii=False, indent=2)}

请按系统提示里的标准，找出具体问题。"""

    # 临时替换模型
    orig = llm.model
    llm.model = model
    try:
        return await llm.chat_json(JUDGE_SYSTEM, user, temperature=0.2, max_tokens=4000)
    finally:
        llm.model = orig


async def main() -> int:
    prd = load("exp_prd")
    ex = load("exp_exec")

    models = [
        "trae/deepseek-v4.1-flash",
        "lobsterai/qwen3.8-max",
        "trae/minimax-m3",
    ]

    results = {}
    for m in models:
        print(f"\n{'='*60}\n评审模型: {m}")
        try:
            r = await judge(m, prd, ex)
            results[m] = r
            print(f"  结论: {r.get('verdict')} — {str(r.get('verdict_reason'))[:100]}")
            print(f"  阻塞项: {len(r.get('blockers') or [])}")
            print(f"  矛盾点: {len(r.get('inconsistencies') or [])}")
            print(f"  缺失项: {len(r.get('missing') or [])}")
            for b in (r.get("blockers") or [])[:3]:
                print(f"    ✗ {str(b.get('where'))[:40]} → {str(b.get('problem'))[:60]}")
            for i in (r.get("inconsistencies") or [])[:2]:
                print(f"    ⚡ {str(i.get('detail'))[:80]}")
        except Exception as e:
            print(f"  FAIL: {type(e).__name__}: {str(e)[:150]}")
            results[m] = {"error": str(e)[:200]}

    with open("data/_exp_judge.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n结果已保存: data/_exp_judge.json")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
