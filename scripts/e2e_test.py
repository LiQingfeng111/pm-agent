"""端到端自测：真实调用网关跑完整五阶段。"""
from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8765"


def turn(pid: str, text: str = "", action: str = "auto", timeout: float = 300.0) -> list[dict]:
    events: list[dict] = []
    with httpx.Client(timeout=timeout, trust_env=False) as c:
        with c.stream("POST", f"{BASE}/api/projects/{pid}/turn",
                      json={"text": text, "action": action}) as r:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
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
                    t = ev.get("type")
                    if t == "status":
                        print(f"   … {ev['text']}")
                    elif t == "message":
                        m = ev["message"]
                        print(f"   [{m['kind']}] {str(m['plain'])[:110]}")
                    elif t == "error":
                        print(f"   !! {ev['text'][:200]}")
                    elif t == "note":
                        print(f"   » {ev['text'][:110]}")
                    elif t == "files":
                        print(f"   files: {[f['name'] for f in ev['paths']]}")
                    elif t == "state":
                        p = ev["project"]
                        print(f"   [state] stage={p['stage']} completeness={p['completeness']}")
    return events


def main() -> int:
    idea = sys.argv[1] if len(sys.argv) > 1 else (
        "做一个自动翻译 Agent，把公司英文技术文档批量翻成中文，术语保持一致，输出 Markdown"
    )
    with httpx.Client(timeout=60, trust_env=False) as c:
        h = c.get(f"{BASE}/api/health").json()
        print("health:", h["ok"], h["llm"].get("ok"), h["search"].get("ok"))
        if not h["llm"].get("ok"):
            print("模型不可用，退出")
            return 1
        pid = c.post(f"{BASE}/api/projects", json={"idea": idea}).json()["project"]["id"]
    print(f"project={pid}\nidea={idea}\n")

    steps = [
        ("T1 首轮澄清", "", "auto"),
        ("T2 回答澄清", "客服团队每周要处理 200 篇英文文档，现在靠人翻，术语前后不一致；"
                       "核心动作是批量翻译 + 术语表校验；交付形态 Web 网页；成功率要求术语一致率 98%", "auto"),
        ("T3 出 PRD", "", "gen_prd"),
        ("T4 改 PRD", "把成功指标补一条：单篇翻译耗时要低于 30 秒；另外非目标再加一条：不做语音翻译", "auto"),
        ("T5 出方案", "", "gen_blueprint"),
        ("T6 对齐", "方案可以，按推荐选型开工，就用 React + FastAPI", "auto"),
        ("T7 落地", "", "auto"),
    ]
    t_all = time.time()
    for name, text, action in steps:
        t0 = time.time()
        print(f"== {name} ==")
        try:
            evs = turn(pid, text, action)
        except Exception as e:  # noqa: BLE001
            print(f"   FAIL: {e}")
            return 1
        errs = [e for e in evs if e.get("type") == "error"]
        print(f"   ({time.time() - t0:.1f}s, {len(evs)} events, {len(errs)} errors)\n")
        if errs and len(errs) == len([e for e in evs if e.get("type") in ("error",)]):
            return 1

    with httpx.Client(timeout=60, trust_env=False) as c:
        d = c.get(f"{BASE}/api/projects/{pid}").json()
        p = d["project"]
        print("=" * 60)
        print(f"stage={p['stage']} completeness={p['completeness']} turn={p['turn']}")
        print(f"prd.title={p['prd'].get('title')}")
        print(f"prd.features={len(p['prd'].get('mvp_features') or [])}")
        print(f"bp.nodes={len(p['blueprint'].get('nodes') or [])} edges={len(p['blueprint'].get('edges') or [])}")
        print(f"bp.layers={[x.get('layer') for x in (p['blueprint'].get('tech_options') or [])]}")
        print(f"stack={p['stack']}")
        print(f"exec.tasks={len(p['exec'].get('tasks') or [])} samples={len(p['exec'].get('code_samples') or [])}")
        print(f"memory={p['memory'][:3]}")
        print(f"messages={len(d['messages'])} versions prd={len(d['versions']['prd'])} "
              f"bp={len(d['versions']['blueprint'])} exec={len(d['versions']['exec'])}")
        files = c.get(f"{BASE}/api/projects/{pid}/files").json()["files"]
        print(f"files={[f['name'] for f in files]}")
        md = c.get(f"{BASE}/api/projects/{pid}/export/prd").json()
        print(f"export prd: {len(md['content'])} chars")
    print(f"\ntotal {time.time() - t_all:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
