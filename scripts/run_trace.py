"""跑一次完整流程并生成可读的全量轨迹报告。

用法：
    PM_TRACE=1 启动服务后
    python scripts/run_trace.py [产品想法]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

# 从 scripts/ 目录直接运行时，把项目根加进 sys.path，
# 否则 from app.llm import llm 会 ModuleNotFoundError
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import httpx

BASE = "http://127.0.0.1:8765"
TRACE_DIR = "data/trace"


def turn(pid: str, text: str = "", action: str = "auto",
         answers: list | None = None) -> list[dict]:
    evs: list[dict] = []
    with httpx.Client(timeout=600, trust_env=False) as c:
        with c.stream("POST", f"{BASE}/api/projects/{pid}/turn",
                      json={"text": text, "action": action,
                            "answers": answers or []}) as r:
            if r.status_code != 200:
                body = r.read().decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {r.status_code}: {body[:200]}")
            buf = ""
            for chunk in r.iter_text():
                buf += chunk
                parts = buf.split("\n\n")
                buf = parts.pop()
                for part in parts:
                    for line in part.split("\n"):
                        if line.startswith("data:"):
                            try:
                                evs.append(json.loads(line[5:].strip()))
                            except json.JSONDecodeError:
                                pass
    return evs


def qpayload(evs: list[dict]) -> dict:
    for e in reversed(evs):
        if e.get("type") == "message" and e["message"].get("kind") == "questions":
            return e["message"]["payload"]
    return {}


def main() -> int:
    idea = sys.argv[1] if len(sys.argv) > 1 else (
        "做一个给连锁奶茶店用的原料保质期管理 Agent，"
        "店员扫码入库，临期自动提醒，减少报损"
    )
    print(f"产品想法：{idea}\n")

    with httpx.Client(timeout=120, trust_env=False) as c:
        pid = c.post(f"{BASE}/api/projects", json={"idea": idea}).json()["project"]["id"]
    print(f"项目 ID: {pid}\n")

    t0 = time.time()

    # 答案池：根据产品想法动态生成，不再写死。
    #
    # 之前写死成奶茶店的数据，结果跑「作业批改」项目时把奶茶店的答案
    # 提交了进去 —— 轨迹里能看到搜索查询变成「全城 30 家店…报损」，
    # 整个 PRD 基于错误数据生成。这种脚本缺陷会污染审查结论。
    #
    # 现在：让模型根据 idea 现场生成一套合理的答案。
    import asyncio as _aio

    from app.llm import llm as _llm

    async def _gen_answers() -> dict:
        sys_p = """你是产品需求的被访者。根据给定的产品想法，给出合理的需求回答。

只输出 JSON，每个字段值是字符串或字符串数组：
{
  "problem": "具体场景下遇到的具体麻烦，带数量和频率",
  "users": "谁会天天用它",
  "core_actions": ["系统替人做完的动作1", "动作2"],
  "delivery_form": "交付形态，如网页/小程序/API",
  "success_metrics": ["可量化指标1（带数字）"],
  "constraints": "预算、工期、技术限制",
  "non_goals": ["明确不做的1"],
  "status_quo": "现在怎么凑合做的"
}

要求：数字要具体（不要写"很多""经常"），结合产品领域给出真实可信的答案。"""
        try:
            d = await _llm.chat_json(sys_p, f"产品想法：{idea}", temperature=0.3,
                                     max_tokens=1200, purpose="测试脚本：生成假设答案")
            return d or {}
        except Exception as e:  # noqa: BLE001
            print(f"  生成答案失败，用空池：{type(e).__name__}")
            return {}

    answers_pool = _aio.run(_gen_answers())
    if answers_pool:
        print(f"已生成答案池：{list(answers_pool.keys())}\n")

    steps = [
        ("首轮澄清", "", "auto", None),
        ("提交结构化回答", "我的回答", "auto", "answers"),
        ("补答第二轮", "", "auto", "answers"),
        ("出 PRD", "可以，出 PRD", "gen_prd", None),
        ("出方案", "可以，出方案", "gen_blueprint", None),
        ("对齐", "方案可以，就按推荐的来", "auto", None),
        ("出落地包", "开始生成落地包", "execute", None),
    ]

    for i, (name, text, action, ans_mode) in enumerate(steps, 1):
        print(f"[{i}/{len(steps)}] {name} …", flush=True)
        answers = None
        if ans_mode == "answers":
            # 先看当前有哪些问题，按 slot 填答案
            with httpx.Client(timeout=60, trust_env=False) as c:
                d = c.get(f"{BASE}/api/projects/{pid}").json()
            cur = []
            for m in reversed(d.get("messages") or []):
                if m.get("kind") == "questions":
                    cur = (m.get("payload") or {}).get("questions") or []
                    break
            answers = [
                {"slot": q["slot"], "values": [answers_pool[q["slot"]]]}
                for q in cur if q.get("slot") in answers_pool
            ]
            if not answers:
                print("    （本次没有可匹配的问题，跳过结构化回答）")
        t = time.time()
        evs = turn(pid, text, action, answers)
        errs = [e.get("text") for e in evs if e.get("type") == "error"]
        print(f"    {len(evs)} 个事件, {time.time()-t:.0f}s"
              + (f", 错误: {errs[0][:80]}" if errs else ""))

    elapsed = time.time() - t0
    print(f"\n总耗时 {elapsed:.0f}s")

    # 生成报告
    trace_file = f"{TRACE_DIR}/{pid}.jsonl"
    try:
        recs = [json.loads(line) for line in open(trace_file, encoding="utf-8") if line.strip()]
    except FileNotFoundError:
        print(f"没找到轨迹文件 {trace_file}（服务启动时 PM_TRACE=1 了吗？）")
        return 1

    out = f"data/trace/REPORT-{pid}.md"
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"# 全量调用轨迹\n\n")
        f.write(f"- 项目 ID：`{pid}`\n")
        f.write(f"- 产品想法：{idea}\n")
        f.write(f"- 总耗时：{elapsed:.0f}s\n")
        f.write(f"- 事件数：{len(recs)}\n\n")
        f.write("---\n\n")

        n_llm = 0
        for r in recs:
            k = r.get("kind")
            if k == "turn_start":
                f.write(f"\n## 轮次开始 (t={r['t']}s) stage={r.get('stage')}\n\n")
                f.write(f"- 用户输入：{r.get('user_text') or '（空）'}\n")
                if r.get("answers"):
                    f.write(f"- 结构化答案：{json.dumps(r['answers'], ensure_ascii=False)}\n")
                f.write(f"- 槽位快照：{json.dumps(r.get('slots_before'), ensure_ascii=False)[:800]}\n")
                if r.get("memory"):
                    f.write(f"- 长期记忆：{json.dumps(r['memory'], ensure_ascii=False)[:600]}\n")
            elif k == "llm":
                n_llm += 1
                f.write(f"\n### 模型调用 #{n_llm} — {r.get('purpose')}\n\n")
                f.write(f"| 项 | 值 |\n|---|---|\n")
                f.write(f"| 模型 | `{r.get('model')}` |\n")
                f.write(f"| 温度 | {r.get('temperature')} |\n")
                f.write(f"| max_tokens | {r.get('max_tokens')} |\n")
                f.write(f"| 耗时 | {r.get('ms')} ms |\n")
                f.write(f"| finish_reason | `{r.get('finish_reason')}` |\n")
                f.write(f"| system 长度 | {len(r.get('system') or '')} 字 |\n")
                f.write(f"| user 长度 | {len(r.get('user') or '')} 字 |\n")
                f.write(f"| 输出长度 | {len(r.get('output') or '')} 字 |\n\n")
                f.write(f"**system prompt**\n\n```\n{r.get('system')}\n```\n\n")
                f.write(f"**user prompt**\n\n```\n{r.get('user')}\n```\n\n")
                f.write(f"**输出**\n\n```json\n{r.get('output')}\n```\n\n")
            elif k == "llm_error":
                f.write(f"\n### 模型调用失败 — {r.get('purpose')}\n\n")
                f.write(f"- 模型：`{r.get('model')}` 第 {r.get('attempt')} 次\n")
                f.write(f"- 错误：`{r.get('error')}`\n")
            elif k == "search":
                f.write(f"\n### 检索 — {r.get('stage')}\n\n")
                f.write(f"- 查询：{json.dumps(r.get('queries'), ensure_ascii=False)}\n")
                f.write(f"- 命中：{r.get('hits')} 条\n\n")
                for i, h in enumerate((r.get("results") or [])[:10], 1):
                    src = h.get("source", "?")
                    tag = {"lib": "库", "github": "GitHub",
                           "vector": "向量", "web": "网页"}.get(src, src)
                    f.write(f"  {i}. [{tag}] {h.get('title','')[:60]}\n")
                    if h.get("rrf"):
                        f.write(f"     RRF={h['rrf']} from={h.get('from')}\n")
                f.write("\n")
            elif k == "verify":
                res = r.get("result") or {}
                f.write(f"\n### 规则自检 — {r.get('stage')}\n\n")
                f.write(f"- 可交付：{res.get('ok')}\n")
                f.write(f"- error={res.get('errors')} warn={res.get('warns')}\n\n")
                for i in (res.get("issues") or []):
                    mark = {"error": "X", "warn": "!", "info": "i"}.get(i["level"], " ")
                    f.write(f"- [{mark}] `{i['code']}` {i.get('where','')}\n")
                    f.write(f"  - {i.get('detail','')}\n")
                    if i.get("fix_hint"):
                        f.write(f"  - 建议：{i['fix_hint']}\n")
                f.write("\n")
            elif k == "review":
                s = r.get("summary") or {}
                f.write(f"\n### 交叉评审\n\n")
                f.write(f"- high={s.get('high')} 冲突={len(s.get('conflicts') or [])}\n\n")
                for c in (s.get("conflicts") or []):
                    f.write(f"- **[{c.get('severity')}]** {c.get('between','')}\n")
                    f.write(f"  - {c.get('detail','')}\n")
                if s.get("risks"):
                    f.write("\n风险：\n")
                    for x in s["risks"]:
                        f.write(f"- {x}\n")
                f.write("\n")
            elif k == "turn_end":
                f.write(f"\n## 轮次结束 (t={r['t']}s) stage={r.get('stage')}\n\n")
                f.write(f"- 清晰度：{r.get('completeness')}\n")
                f.write(f"- 槽位：{json.dumps(r.get('slots_after'), ensure_ascii=False)[:1000]}\n\n")

    print(f"\n轨迹文件：{trace_file}")
    print(f"可读报告：{out}")
    print(f"模型调用次数：{n_llm}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
