"""验证结构化答案回填：自己填的内容是否进了正确的槽位。

这是本轮修复的核心。之前的做法是把答案拼成
「问题：答案」的文字丢给模型，模型得自己猜这句该归到哪个维度，
实测会漏、会放错格子。

现在前端带 slot 上传，后端按 slot 直接写回，零歧义。
"""
from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8765"


def turn(pid: str, text: str, answers: list[dict], timeout: float = 400.0) -> list[dict]:
    events: list[dict] = []
    with httpx.Client(timeout=timeout, trust_env=False) as c:
        with c.stream("POST", f"{BASE}/api/projects/{pid}/turn",
                      json={"text": text, "action": "auto", "answers": answers}) as r:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"HTTP {r.status_code}")
            buf = ""
            for chunk in r.iter_text():
                buf += chunk
                parts = buf.split("\n\n")
                buf = parts.pop()
                for part in parts:
                    line = next((l for l in part.split("\n") if l.startswith("data:")), None)
                    if not line:
                        continue
                    try:
                        events.append(json.loads(line[5:].strip()))
                    except json.JSONDecodeError:
                        continue
    return events


def questions_of(events: list[dict]) -> dict:
    for e in events:
        if e.get("type") == "message" and e["message"]["kind"] == "questions":
            return e["message"]["payload"]
    return {}


def main() -> int:
    with httpx.Client(timeout=60, trust_env=False) as c:
        pid = c.post(f"{BASE}/api/projects", json={
            "idea": "做一个合同审查 Agent，帮法务看采购合同的风险条款"
        }).json()["project"]["id"]
    print(f"项目: {pid}\n")

    # 第一轮：什么都不说，让它出题
    evs = turn(pid, "", [])
    q = questions_of(evs)
    qs = q.get("questions") or []
    print(f"首轮追问 {len(qs)} 个，各题 slot：")
    for x in qs:
        print(f"  · slot={x.get('slot')!r:20} {x.get('question','')[:40]}")

    slots = {x.get("slot") for x in qs if x.get("slot")}
    if not slots:
        print("\n❌ 模型没有输出 slot 字段，回填无法工作")
        return 1

    # 第二轮：用「自己填」的方式回答，全部给自定义内容
    print("\n=== 用自定义内容回答（模拟用户点「自己填」）===")
    custom_answers = [
        {"slot": "problem", "values": ["我们法务组 5 个人，每月要看 80-120 份采购合同，每份 30 页起，人工看一份要 2 小时"]},
        {"slot": "delivery_form", "values": ["做成网页，法务上传 PDF 或 Word，页面上标出风险条款并给修改建议"]},
        {"slot": "success_metrics", "values": ["高风险条款（无限责任、单方解约权）召回率要到 95% 以上，误报率控制在 20% 以内"]},
    ]
    preview = "；".join(f"{a['slot']}={a['values'][0][:30]}" for a in custom_answers)
    evs = turn(pid, preview, custom_answers)

    # 检查回填
    with httpx.Client(timeout=60, trust_env=False) as c:
        d = c.get(f"{BASE}/api/projects/{pid}").json()["project"]
    saved = d["prd"].get("_slots") or {}

    print("\n=== 槽位回填结果 ===")
    fails = []
    for a in custom_answers:
        slot = a["slot"]
        expect = a["values"][0]
        got = saved.get(slot)
        got_str = "、".join(got) if isinstance(got, list) else str(got or "")
        # 判定标准：用户原话的「特征片段」必须原样保留。
        # 不要求全等（模型可能补标点），但关键措辞不能被改写。
        # 取前 12 字做严格校验，模型不该动这段。
        head = expect[:12]
        ok = head in got_str
        print(f"  {'✓' if ok else '✗'} {slot}")
        print(f"      原文开头: {head}")
        print(f"      实际内容: {got_str[:60]}")
        if not ok:
            fails.append(f"{slot}：用户原话被改写（期望开头「{head}」）")

    # 检查是否串到别的槽位
    print("\n=== 串位检查（不该出现在别的格子）===")
    all_others = {}
    for k, v in saved.items():
        if k in ("problem", "delivery_form", "success_metrics"):
            continue
        txt = "、".join(v) if isinstance(v, list) else str(v or "")
        if txt.strip():
            all_others[k] = txt
    leaked = []
    for a in custom_answers:
        key = a["values"][0][:15]
        for k, txt in all_others.items():
            if key in txt:
                leaked.append(f"{a['slot']} 的内容串到了 {k}")
    if leaked:
        print("  ✗ " + "；".join(leaked))
        fails.extend(leaked)
    else:
        print("  ✓ 没有串位")

    # 检查下一轮是否还重复问已答的
    print("\n=== 下一轮是否重复追问已答内容 ===")
    nxt = questions_of(evs)
    nq = nxt.get("questions") or []
    asked_slots = [x.get("slot") for x in nq]
    print(f"  追问 {len(nq)} 个，slot={asked_slots}")
    dup = [s for s in ("problem", "delivery_form", "success_metrics") if s in asked_slots]
    if dup:
        print(f"  ⚠ 又问了已答的槽位：{dup}（模型可能想细化，可接受）")
    else:
        print("  ✓ 没有重复问已填的槽位")

    print()
    if fails:
        print("FAILED:")
        for f in fails:
            print("  -", f)
        return 1
    print("结构化回填验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
