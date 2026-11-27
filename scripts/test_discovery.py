"""验证澄清循环的改进：主动追问 + 收尾条件硬校验。"""
from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8765"


def turn(pid: str, text: str = "", action: str = "auto", timeout: float = 400.0) -> list[dict]:
    events: list[dict] = []
    with httpx.Client(timeout=timeout, trust_env=False) as c:
        with c.stream("POST", f"{BASE}/api/projects/{pid}/turn",
                      json={"text": text, "action": action}) as r:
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
            "idea": "做一个会议纪要 Agent，把录音转成结论和待办"
        }).json()["project"]["id"]
    print(f"项目: {pid}\n")

    steps = [
        ("T1 首轮", ""),
        # 故意给含糊回答，看它会不会继续追问
        ("T2 含糊回答", "差不多吧，就是开会用的"),
        ("T3 仍然含糊", "我说不准，你看着办"),
        # 开始给实质信息
        ("T4 给问题", "每周 10-15 场会，每场 1 小时，人工整理要 40 分钟"),
        ("T5 给用户和形态", "产品经理和研发用，做成网页，上传录音文件"),
        ("T6 给指标和边界", "准确率要到 85%，不做实时翻译，不做视频"),
    ]

    ready_turn = None
    for i, (name, text) in enumerate(steps, 1):
        evs = turn(pid, text)
        q = questions_of(evs)
        n_q = len(q.get("questions") or [])
        ready = q.get("ready_for_prd")
        comp = q.get("completeness", 0)
        missing = q.get("missing") or []
        print(f"{name}: 问题数={n_q} ready={ready} 清晰度={comp}% 缺={missing}")
        for qq in (q.get("questions") or []):
            print(f"    · {qq.get('question', '')[:50]}")
        if ready and ready_turn is None:
            ready_turn = i

    print()
    # 判断改进是否生效
    fails = []
    if ready_turn is not None and ready_turn <= 3:
        fails.append(f"过早 ready（第 {ready_turn} 轮就放行，含糊回答不该放行）")

    with httpx.Client(timeout=60, trust_env=False) as c:
        d = c.get(f"{BASE}/api/projects/{pid}").json()["project"]
    slots = d["prd"].get("_slots") or {}
    print("最终槽位：")
    for k in ("problem", "users", "core_actions", "delivery_form",
              "success_metrics", "constraints", "non_goals"):
        v = slots.get(k)
        filled = bool(v and (any(str(x).strip() for x in v) if isinstance(v, list) else str(v).strip()))
        print(f"  {'✓' if filled else '✗'} {k}: {str(v)[:50] if v else '空'}")

    print()
    if fails:
        print("FAILED:")
        for f in fails:
            print("  -", f)
        return 1
    print("澄清循环验证通过：含糊回答没有触发提前放行")
    return 0


if __name__ == "__main__":
    sys.exit(main())
