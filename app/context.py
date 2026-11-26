"""上下文构建：决定每个阶段该看到什么信息。

为什么单独抽出来：
之前每个阶段各自手写 `prd.get(...)`，导致落地包阶段漏掉了
data_contract / non_goals / workflows 三个关键字段，
接口和实体对不上就是这么来的。

这里统一管理，并且做**预算控制**：大字段裁剪、小字段全传，
避免"想传的没传，传了的挤占空间"。
"""
from __future__ import annotations

import json
from typing import Any

# 各阶段的 token 预算（按字符数估算，中文约 2 字符/token）
BUDGET = {
    "prd": 12_000,       # 生成 PRD 时：澄清槽位 + 历史，不需要全量
    "blueprint": 14_000,  # 生成方案时：PRD 全貌
    "exec": 18_000,      # 落地包：PRD 关键字段 + 方案 + 契约，最重
    "align": 8_000,
}


def _s(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _clip_list(items: list, n: int) -> list:
    return items[:n] if isinstance(items, list) else items


def prd_for_exec(prd: dict) -> dict:
    """落地包阶段需要的 PRD 视图。

    顺序体现优先级：约束和契约在前（决定"能不能做对"），
    描述性内容在后（决定"写得多好"）。

    这是修复断链的核心：
    - data_contract 全量传（接口字段必须对得上）
    - non_goals 全量传（防止生成被明确排除的功能）
    - workflows 传全（接口要覆盖端到端流程）
    - mvp_features 只传 P0/P1，描述截断（细节在契约里）
    """
    features = prd.get("mvp_features") or []
    # 按优先级排序，P0 优先，最多 8 条
    def prio(f: dict) -> int:
        return {"P0": 0, "P1": 1, "P2": 2}.get(str(f.get("priority", "P2")), 3)

    feats = sorted(features, key=prio)[:8]

    return {
        # ---- 必须完整的部分 ----
        "non_goals": prd.get("non_goals") or [],
        "data_contract": prd.get("data_contract") or [],
        "workflows": prd.get("workflows") or [],
        # ---- 功能：保留优先级和名称，描述截断 ----
        "mvp_features": [
            {
                "name": f.get("name"),
                "priority": f.get("priority"),
                "desc": (f.get("desc") or "")[:120],
            }
            for f in feats
        ],
        # ---- 设计约束 ----
        "agent_design": {
            k: v for k, v in (prd.get("agent_design") or {}).items()
            if k in ("tools", "human_in_the_loop", "fallback")
        },
        "metrics": [
            {"name": m.get("name"), "target": m.get("target")}
            for m in (prd.get("metrics") or [])
        ],
        "one_liner": prd.get("one_liner"),
        "tech_hint": prd.get("tech_hint"),
    }


def prd_for_blueprint(prd: dict) -> dict:
    """方案阶段：需要看清全貌，但可以精简重复描述。"""
    return {
        "one_liner": prd.get("one_liner"),
        "problem_statement": (prd.get("problem_statement") or "")[:400],
        "target_users": prd.get("target_users") or [],
        "mvp_features": prd.get("mvp_features") or [],
        "workflows": prd.get("workflows") or [],
        "data_contract": prd.get("data_contract") or [],
        "agent_design": prd.get("agent_design") or {},
        "non_goals": prd.get("non_goals") or [],
        "metrics": prd.get("metrics") or [],
        "tech_hint": prd.get("tech_hint"),
    }


def blueprint_for_exec(bp: dict, stack: dict) -> dict:
    """落地包阶段需要的方案视图：只要架构和选型，不要展示性内容。"""
    nodes = bp.get("nodes") or []
    return {
        "architecture_style": bp.get("architecture_style"),
        "summary": (bp.get("summary") or "")[:300],
        # 节点只留 label + desc 前段，去掉坐标等无关字段
        "nodes": [
            {"label": n.get("label"), "type": n.get("type"), "desc": (n.get("desc") or "")[:80]}
            for n in nodes
        ],
        "stack": stack,
    }


def fit(label: str, parts: dict[str, str]) -> str:
    """按预算拼接，超了就从后往前丢低优先级块。

    每个块带权重：调用方按重要性排列传入顺序。
    """
    budget = BUDGET.get(label, 12_000)
    out: list[str] = []
    used = 0
    for name, text in parts.items():
        if not text:
            continue
        seg = f"\n## {name}\n{text}"
        if used + len(seg) > budget:
            out.append(f"\n## {name}\n（内容过长已省略，共 {len(text)} 字符）")
            continue
        out.append(seg)
        used += len(seg)
    return "".join(out)


# ---------------------------------------------------------------------------
# 对话历史：全量传递
# ---------------------------------------------------------------------------

# 单条消息的软上限。只为了挡住极端长的产出（比如整份 PRD 被重复贴进对话），
# 正常的一句用户输入、一轮追问都在这个范围内，不会被截。
PER_MSG_CAP = 4_000


def full_history(messages: list[dict], budget: int = 30_000) -> str:
    """把对话历史全量格式化给模型。

    设计说明（为什么不再筛选）：
    之前的 pick_relevant_history() 只挑「含约束词/含数字」的消息，
    导致用户说过的其他重要上下文（比如"我们是给客服用的"、"先做最小版本"）
    全部丢失，后续阶段看不到，容易做出偏离需求的东西。

    现在改成全量，只做两件事：
    1. 跳过 note（纯状态提示，无信息量）
    2. 单条消息超过 PER_MSG_CAP 时截断（防止历史里夹带整份 PRD）

    预算控制：如果总长度超出 budget，从最早的开始丢，
    但**永远保留第一条（用户原始需求）和最后 3 条**。
    """
    if not messages:
        return ""

    entries: list[tuple[int, str]] = []
    for idx, m in enumerate(messages):
        if m.get("kind") == "note":
            continue
        text = (m.get("plain") or "").strip()
        if not text:
            # 结构化消息（追问卡/PRD/方案）回退到 payload 里的关键字段
            pl = m.get("payload") or {}
            text = (pl.get("reply") or pl.get("summary") or pl.get("text") or "").strip()
        if not text:
            continue

        role = "用户" if m.get("role") == "user" else "PM"
        if len(text) > PER_MSG_CAP:
            text = text[:PER_MSG_CAP] + f"…（后略 {len(text) - PER_MSG_CAP} 字）"
        entries.append((idx, f"{role}：{text}"))

    if not entries:
        return ""

    # 预算控制：保头保尾
    total = sum(len(e[1]) for e in entries)
    if total <= budget:
        return "\n".join(e[1] for e in entries)

    keep_head = entries[:1]          # 第一条：用户的原始想法
    keep_tail = entries[-3:]         # 最近三轮：当前状态
    middle = entries[1:-3]

    avail = budget - sum(len(e[1]) for e in keep_head + keep_tail)
    picked: list[str] = []
    # 从最近的往前挑，直到预算用完
    for _idx, line in reversed(middle):
        if avail - len(line) < 0:
            break
        picked.append(line)
        avail -= len(line)
    picked.reverse()

    head = "\n".join(e[1] for e in keep_head)
    tail = "\n".join(e[1] for e in keep_tail)
    omitted = len(middle) - len(picked)
    mid = "\n".join(picked)
    if omitted > 0:
        mid += f"\n（中间省略 {omitted} 条较早的对话）"
    return "\n".join(x for x in (head, mid, tail) if x)


def history_block(messages: list[dict], budget: int = 30_000) -> str:
    """兼容旧调用名，内部走全量逻辑。"""
    return full_history(messages, budget)
