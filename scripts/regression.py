"""回归测试：话题冲突、选型口述覆盖、对齐通过、stub 完整性。"""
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
                    ev = json.loads(line[5:].strip())
                    events.append(ev)
    return events


def show(name: str, evs: list[dict]) -> None:
    print(f"-- {name}")
    for e in evs:
        t = e.get("type")
        if t == "message":
            m = e["message"]
            p = m["payload"]
            extra = ""
            if m["kind"] == "questions":
                extra = f" conflict={p.get('topic_conflict')} ready={p.get('ready_for_prd')} "
                extra += f"q={[q.get('question','')[:24] for q in p.get('questions') or []]}"
            print(f"   [{m['kind']}]{extra} {str(m['plain'])[:90]}")
        elif t == "error":
            print(f"   !! {e['text'][:160]}")
        elif t == "state":
            p = e["project"]
            print(f"   state stage={p['stage']} stack={list((p.get('stack') or {}).items())[:2]}")
        elif t == "note":
            print(f"   » {e.get('text','')[:90]}")


def main() -> int:
    fails = []
    with httpx.Client(timeout=60, trust_env=False) as c:
        pid = c.post(f"{BASE}/api/projects", json={
            "idea": "做一个自动翻译 Agent，把英文技术文档批量翻成中文，术语一致，输出 Markdown"
        }).json()["project"]["id"]
    print(f"pid={pid}")

    print("\n[1] 首轮澄清")
    show("T1", turn(pid, ""))

    print("\n[2] 话题冲突：用户突然说工单分诊")
    evs = turn(pid, "其实我想做的是客服工单分诊 Agent，自动判断紧急度派单")
    show("T2", evs)
    q = next((e["message"]["payload"] for e in evs
              if e.get("type") == "message" and e["message"]["kind"] == "questions"), {})
    if not q.get("topic_conflict"):
        fails.append("话题冲突未被识别")
    slots = q.get("slots") or {}
    if slots.get("problem") and "工单" in str(slots.get("problem")):
        fails.append("冲突时槽位被覆盖")
    if q.get("ready_for_prd"):
        fails.append("冲突时仍标记 ready")

    print("\n[3] 用户明确换方向 → redirect")
    with httpx.Client(timeout=60, trust_env=False) as c:
        r = c.post(f"{BASE}/api/projects/{pid}/redirect",
                   json={"idea": "做一个客服工单分诊 Agent，自动判断类型与紧急度并派单"})
        print("   redirect:", r.status_code, r.json()["project"]["stage"])
    evs = turn(pid, "")
    show("T3", evs)

    print("\n[4] 补全澄清并出 PRD")
    show("T4a", turn(pid, "客服每天 300 张工单，现在组长人工看；核心是自动分类+判紧急度+派给对应组；"
                          "Web 网页；准确率要到 90%；不做自动回复客户"))
    show("T4b", turn(pid, "", "gen_prd"))

    print("\n[5] 出方案")
    evs = turn(pid, "", "gen_blueprint")
    show("T5", evs)

    print("\n[6] 口述选型 + 对齐通过")
    evs = turn(pid, "方案可以，就这样开工。前端就用 Vue 3，后端用 FastAPI")
    show("T6", evs)
    with httpx.Client(timeout=60, trust_env=False) as c:
        p = c.get(f"{BASE}/api/projects/{pid}").json()["project"]
    print(f"   stack={p['stack']}")
    if p["stage"] != "aligned":
        fails.append(f"口述选型后未进入 aligned（stage={p['stage']}）")
    fe = (p["stack"] or {}).get("前端", "")
    if "Vue" not in fe:
        fails.append(f"前端选型未按用户口述覆盖为 Vue，实际={fe}")
    # 选型名不得有被截断的括号
    for layer in p["blueprint"].get("tech_options") or []:
        for o in layer.get("options") or []:
            n = o["name"]
            if n.count("（") != n.count("）") or n.count("(") != n.count(")"):
                fails.append(f"选型名括号不配对：{n}")

    print("\n[7] 落地包")
    evs = turn(pid, "", "execute")
    show("T7", evs)
    with httpx.Client(timeout=60, trust_env=False) as c:
        d = c.get(f"{BASE}/api/projects/{pid}").json()["project"]
    ex = d["exec"]
    print(f"   stage={d['stage']} tasks={len(ex.get('tasks') or [])} "
          f"api={len(ex.get('api_spec') or [])} samples={len(ex.get('code_samples') or [])} "
          f"files={len(ex.get('file_tree') or [])} accept={len(ex.get('acceptance') or [])}")
    if not ex.get("tasks"):
        fails.append("落地包无任务")
    if not ex.get("code_samples"):
        fails.append("落地包无代码骨架")
    if d["stage"] != "done":
        fails.append(f"未进入 done（{d['stage']}）")

    print("\n" + "=" * 56)
    if fails:
        print(f"FAILED {len(fails)} 项：")
        for f in fails:
            print("  -", f)
        return 1
    print("全部回归用例通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
