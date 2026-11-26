"""验证 pgvector 语义能力：话题漂移检测 + 记忆召回 + 资料复用。"""
from __future__ import annotations

import asyncio
import json
import sys

import httpx

sys.path.insert(0, ".")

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
                # 只处理完整的 "data: ...\n\n" 块，剩余部分留到下一轮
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


def main() -> int:
    fails: list[str] = []
    with httpx.Client(timeout=60, trust_env=False) as c:
        h = c.get(f"{BASE}/api/health").json()
        vec = h["db"].get("vector", {})
        print(f"vector: {vec.get('ok')} / {vec.get('dim')} dim / {vec.get('stats')}")
        if not vec.get("ok"):
            fails.append("pgvector 未就绪")

        pid = c.post(f"{BASE}/api/projects", json={
            "idea": "做一个英文技术文档批量翻译 Agent，术语必须全篇一致，输出 Markdown"
        }).json()["project"]["id"]

    print(f"pid={pid}")

    # 1) 首轮：建立话题基线
    evs = turn(pid, "")
    print("\n[1] 首轮澄清（建立话题基线）")
    for e in evs:
        if e.get("type") == "message" and e["message"]["kind"] == "questions":
            print("   ", str(e["message"]["plain"])[:80])

    # 2) 同话题追问：不应触发冲突
    evs = turn(pid, "客服团队每周 200 篇，现在靠人翻，术语前后不一致，想做成网页工具")
    q = next((e["message"]["payload"] for e in evs
              if e.get("type") == "message" and e["message"]["kind"] == "questions"), {})
    print(f"\n[2] 同话题追问: conflict={q.get('topic_conflict')}（期望 False）")
    if q.get("topic_conflict"):
        fails.append("同话题被误判为冲突")

    # 3) 换话题：语义漂移应被发现
    evs = turn(pid, "我想改成做客服工单自动分诊派单")
    q = next((e["message"]["payload"] for e in evs
              if e.get("type") == "message" and e["message"]["kind"] == "questions"), {})
    print(f"[3] 换话题: conflict={q.get('topic_conflict')}（期望 True）")
    if not q.get("topic_conflict"):
        fails.append("换话题未被识别为冲突")

    # 4) 记忆语义召回：应能找回"术语一致"相关记忆
    with httpx.Client(timeout=90, trust_env=False) as c:
        sem = c.get(f"{BASE}/api/search/semantic",
                    params={"q": "翻译要保证用词统一", "limit": 5}).json()
    print(f"\n[4] 语义召回记忆（ready={sem['ready']}）")
    for m in sem["memories"][:3]:
        print(f"    {m['score']:.3f}  {m['content'][:52]}")
    if not sem["memories"]:
        fails.append("语义召回无结果")
    elif not any("术语" in m["content"] or "翻译" in m["content"] for m in sem["memories"][:3]):
        fails.append("语义召回结果不相关")

    # 5) 出 PRD 与方案，验证语义复用链路不报错
    print("\n[5] PRD + 方案（验证语义复用链路）")
    evs = turn(pid, "按原方向继续：批量翻译英文文档，术语一致，Web 网页，准确率 98%", "gen_prd")
    evs = turn(pid, "", "gen_blueprint")
    web = next((e["message"]["payload"] for e in evs
                if e.get("type") == "message" and e["message"]["kind"] == "web"), None)
    errs = [e["text"] for e in evs if e.get("type") == "error"]
    print(f"   web检索={bool(web)} errors={len(errs)}")
    if errs:
        fails.append(f"方案阶段报错: {errs[0][:80]}")

    # 6) 向量库统计
    with httpx.Client(timeout=60, trust_env=False) as c:
        h = c.get(f"{BASE}/api/health").json()
    st = h["db"]["vector"]["stats"]
    print(f"\n[6] 向量库: {json.dumps(st, ensure_ascii=False)}")
    if not st.get("memories"):
        fails.append("记忆向量为空")

    print("\n" + "=" * 56)
    if fails:
        print(f"FAILED {len(fails)}:")
        for f in fails:
            print("  -", f)
        return 1
    print("pgvector 全部验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
