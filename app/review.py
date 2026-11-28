"""交付前的模型交叉评审。

和 verify.py 的分工：
- verify.py：确定性规则，查"硬伤"（接口缺了、字段对不上）
- 本模块    ：模型判断，查"软伤"（逻辑矛盾、设计不合理）

为什么两者都要：
规则查不出「耗时≤30秒 与 准确率≥98% 可能互相冲突」这种语义问题；
模型评审可能幻觉，但能发现规则想不到的角度。

评审结论**不作为交付阻塞**，只作为提示 —— 因为模型判断有不确定性。
"""
from __future__ import annotations

import json

from .llm import LLMError, llm

REVIEW_SYSTEM = """你是一名资深技术评审。任务是找出方案里的**具体矛盾**，不是打分。

只报告能明确指出位置的问题。判断标准：

1. 指标冲突：两个指标在技术上难以同时达成？（例：要求极低延迟 + 极高准确率）
2. 功能矛盾：某个功能与「非目标」冲突？
3. 架构不匹配：选型与功能需求不匹配？（例：要求大规模并发但选了单机 SQLite）
4. 验收不可测：某条验收标准无法用明确手段验证？

不要报告：
- "建议补充文档" 这类无信息量的话
- 你无法指出具体位置的问题
- 纯风格偏好

输出 JSON：
{
  "conflicts": [
    {"between": "A 与 B", "detail": "为什么冲突", "severity": "high|medium|low"}
  ],
  "risks": ["具体的落地风险，每条不超过 40 字"],
  "confidence": "对上述判断的确信程度: high|medium|low"
}

如果方案本身没有明显矛盾，conflicts 返回空数组。不要为了凑数而编造问题。"""


def _payload(prd: dict, ex: dict) -> dict:
    """只给评审需要的部分，控制 token。"""
    return {
        "定位": prd.get("one_liner"),
        "非目标": prd.get("non_goals"),
        "功能": [
            {"name": f.get("name"), "priority": f.get("priority")}
            for f in (prd.get("mvp_features") or [])
        ],
        "指标": [
            {"name": m.get("name"), "target": m.get("target")}
            for m in (prd.get("metrics") or [])
        ],
        "技术栈": ex.get("_stack") or {},
        "接口数": len(ex.get("api_spec") or []),
        "任务数": len(ex.get("tasks") or []),
        "验收标准": (ex.get("acceptance") or [])[:8],
    }


async def review(prd: dict, ex: dict, model: str | None = None) -> dict | None:
    """跑一次交叉评审。失败返回 None，不阻塞主流程。"""
    payload = _payload(prd, ex)
    user = f"""请评审这份方案：

{json.dumps(payload, ensure_ascii=False, indent=2)}"""

    orig = llm.model
    if model:
        llm.model = model
    try:
        # 用略高的温度，避免和生成用同一套确定性路径
        return await llm.chat_json(
            REVIEW_SYSTEM, user, temperature=0.3, max_tokens=2500,
            purpose="⑦ 交叉评审（独立模型查语义矛盾）",
        )
    except LLMError as e:
        print(f"[review] 交叉评审失败（不影响交付）：{e}")
        return None
    except Exception as e:  # noqa: BLE001
        print(f"[review] 交叉评审异常：{type(e).__name__}: {e}")
        return None
    finally:
        llm.model = orig


def summarize(result: dict | None) -> dict:
    """把评审结果规整成前端能直接展示的形状。"""
    if not result:
        return {"ok": False, "reason": "评审未完成"}

    conflicts = []
    for c in (result.get("conflicts") or []):
        if not isinstance(c, dict):
            continue
        sev = str(c.get("severity") or "medium").lower()
        if sev not in ("high", "medium", "low"):
            sev = "medium"
        conflicts.append({
            "between": str(c.get("between") or "")[:120],
            "detail": str(c.get("detail") or "")[:300],
            "severity": sev,
        })

    risks = [str(r)[:80] for r in (result.get("risks") or []) if r][:6]

    return {
        "ok": True,
        "conflicts": conflicts,
        "risks": risks,
        "high": sum(1 for c in conflicts if c["severity"] == "high"),
        "confidence": str(result.get("confidence") or "medium"),
    }
