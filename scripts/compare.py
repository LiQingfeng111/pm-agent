"""对比改造前后的效果：取最新项目，跑自检，看问题数变化。"""
from __future__ import annotations

import json
import sys
import urllib.request

sys.path.insert(0, ".")

from app import verify

BASE = "http://127.0.0.1:8765"


def get(path: str) -> dict:
    with urllib.request.urlopen(f"{BASE}{path}", timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    projects = get("/api/projects")["projects"]
    done = [p for p in projects if p["stage"] == "done"]

    lines: list[str] = []
    lines.append(f"共 {len(done)} 个已完成项目\n")

    # 只看最近 3 个（含改造后的）
    for p in done[:3]:
        d = get(f"/api/projects/{p['id']}")
        prd = d["project"].get("prd") or {}
        ex = d["project"].get("exec") or {}
        if not prd or not ex:
            continue

        lines.append("=" * 70)
        lines.append(f"项目: {p['title'][:40]}")
        lines.append(f"ID:   {p['id']}")

        # 是否带自检结果
        v = ex.get("_verify")
        rv = ex.get("_review")

        if v:
            lines.append(f"\n【内置自检结果】")
            lines.append(f"  可交付: {v.get('ok')}")
            lines.append(f"  error={v.get('errors')} warn={v.get('warns')}")
            for i in (v.get("issues") or [])[:6]:
                mark = {"error": "X", "warn": "!", "info": "i"}.get(i["level"], " ")
                lines.append(f"  [{mark}] {i['code']} {i['where'][:40]}")
                lines.append(f"       {i['detail'][:70]}")
        else:
            lines.append("\n【无内置自检结果】—— 这是改造前生成的")

        if rv and rv.get("ok"):
            lines.append(f"\n【交叉评审】high={rv.get('high')} 冲突={len(rv.get('conflicts') or [])}")
            for c in (rv.get("conflicts") or [])[:4]:
                lines.append(f"  ⚡ [{c['severity']}] {c['between'][:50]}")
                lines.append(f"      {c['detail'][:80]}")
            for r in (rv.get("risks") or [])[:3]:
                lines.append(f"  · {r[:70]}")

        # 用当前验证器重新跑一遍，做横向对比
        fresh = verify.check_all(prd, ex)
        lines.append(f"\n【用当前规则重新检查】error={len(fresh.errors)} warn={len(fresh.warns)}")
        if fresh.errors:
            for i in fresh.errors[:5]:
                lines.append(f"  X {i.code} {i.where[:40]} — {i.detail[:60]}")

        # P0 覆盖情况
        p0 = [f for f in (prd.get("mvp_features") or []) if f.get("priority") == "P0"]
        task_text = " ".join(f"{t.get('title','')}{t.get('desc','')}" for t in (ex.get("tasks") or []))
        api_text = " ".join(f"{a.get('path','')}{a.get('req','')}{a.get('resp','')}" for a in (ex.get("api_spec") or []))
        covered_task = 0
        covered_api = 0
        for f in p0:
            name = f.get("name") or ""
            if name and (name in task_text or any(p in task_text for p in name.split() if len(p) >= 2)):
                covered_task += 1
            if name and (name in api_text or any(p in api_text for p in name.split() if len(p) >= 2)):
                covered_api += 1
        lines.append(f"\n【P0 覆盖】共 {len(p0)} 个：任务覆盖 {covered_task}，接口覆盖 {covered_api}")
        lines.append(f"  接口数={len(ex.get('api_spec') or [])} 任务数={len(ex.get('tasks') or [])}")
        lines.append("")

    out = "\n".join(lines)
    with open("data/_compare.txt", "w", encoding="utf-8") as f:
        f.write(out)
    print(f"对比结果写入 data/_compare.txt（{len(out)} 字符）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
