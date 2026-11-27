"""综合实战测试：跑完整流程，逐项检查每个功能是否真的实现了。

不是跑一遍看有没有报错，而是每一项都去验证输出是否符合预期。
"""
from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8765"
FAILS: list[str] = []
WARNS: list[str] = []


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def fail(msg: str) -> None:
    print(f"  ✗ {msg}")
    FAILS.append(msg)


def warn(msg: str) -> None:
    print(f"  ⚠ {msg}")
    WARNS.append(msg)


def check(cond: bool, good: str, bad: str) -> bool:
    if cond:
        ok(good)
    else:
        fail(bad)
    return cond


def turn(pid: str, text: str = "", action: str = "auto",
         answers: list | None = None, timeout: float = 600.0) -> list[dict]:
    evs: list[dict] = []
    with httpx.Client(timeout=timeout, trust_env=False) as c:
        payload = {"text": text, "action": action, "answers": answers or []}
        with c.stream("POST", f"{BASE}/api/projects/{pid}/turn", json=payload) as r:
            if r.status_code != 200:
                body = r.read().decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {r.status_code}: {body[:400]}")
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


def get_project(pid: str) -> dict:
    with httpx.Client(timeout=120, trust_env=False) as c:
        return c.get(f"{BASE}/api/projects/{pid}").json()


def last_payload(evs: list[dict], kind: str) -> dict:
    """取最近一条指定类型的消息内容。

    注意：payload 是嵌套结构，实际形如
      prd       → {"prd": {...}, "version": N, "note": ...}
      blueprint → {"blueprint": {...}, "version": N}
      exec      → {"exec": {...}, "verify": {...}, "version": N}
    所以要按 kind 取内层对象，不能直接读顶层。
    """
    for e in reversed(evs):
        if e.get("type") == "message" and e["message"].get("kind") == kind:
            p = e["message"].get("payload") or {}
            # 有同名内层对象就取内层，否则退回顶层
            if isinstance(p.get(kind), dict):
                return p[kind]
            return p
    return {}


def errs_of(evs: list[dict]) -> list[str]:
    return [e.get("text", "") for e in evs if e.get("type") == "error"]


# ===========================================================================

IDEAS = [
    ("A", "做一个会议纪要 Agent，把录音转成结论和待办，给产品经理和研发用"),
    ("B", "做一个电商商品描述生成器，输入 SKU 和卖点，输出各平台适配的文案"),
    ("C", "做一个毕业论文格式检查工具，学生上传 Word，自动挑出格式不合规的地方"),
]


def run_one(tag: str, idea: str) -> None:
    print(f"\n{'='*72}")
    print(f"任务 {tag}：{idea[:40]}...")
    print("=" * 72)

    t0 = time.time()
    with httpx.Client(timeout=120, trust_env=False) as c:
        pid = c.post(f"{BASE}/api/projects", json={"idea": idea}).json()["project"]["id"]
    print(f"项目 {pid}\n")

    # ---------- 阶段 1：澄清 ----------
    print("[1] 澄清")
    evs = turn(pid, "")
    e = errs_of(evs)
    if e:
        fail(f"首轮报错：{e[0][:100]}")
        return
    q = last_payload(evs, "questions")
    qs = q.get("questions") or []
    check(len(qs) >= 1, f"生成 {len(qs)} 个追问", "没生成追问")
    check(bool(q.get("reply")), "有自然语言回应", "没有 reply")
    slots_with_slot = [x for x in qs if x.get("slot")]
    check(len(slots_with_slot) == len(qs) and len(qs) > 0,
          f"全部 {len(qs)} 题都带 slot", f"只有 {len(slots_with_slot)}/{len(qs)} 题带 slot")
    check(all(x.get("why") for x in qs), "每题都有 why", "有题缺 why")
    check(all(x.get("plain") for x in qs), "每题都有 plain 解释", "有题缺 plain")
    check(all(len(x.get("options") or []) >= 2 for x in qs), "每题至少 2 个选项", "有题选项不足")

    # ---------- 结构化回答 ----------
    print("\n[2] 结构化回答回填")
    if slots_with_slot:
        answers = []
        vals = {
            "problem": "每天大概 20 份待处理，每份耗时 30 分钟，主要靠人工",
            "users": "我们团队 8 个人，主要是产品和研发",
            "core_actions": ["自动提取关键信息", "生成结构化输出"],
            "delivery_form": "做成网页，上传文件后在线看结果",
            "success_metrics": ["准确率 90% 以上", "单份处理 2 分钟内"],
            "constraints": "预算有限，优先用现成模型",
            "non_goals": ["不做移动端", "不做多人协作"],
            "status_quo": "现在靠 Excel 手工整理",
        }
        for x in slots_with_slot[:3]:
            s = x["slot"]
            v = vals.get(s)
            if v:
                answers.append({"slot": s, "values": v if isinstance(v, list) else [v]})
        if answers:
            evs = turn(pid, "我的回答", answers=answers)
            e = errs_of(evs)
            if e:
                fail(f"提交回答报错：{e[0][:100]}")
            saved = (get_project(pid)["project"].get("prd") or {}).get("_slots") or {}
            for a in answers:
                got = saved.get(a["slot"])
                got_s = "、".join(got) if isinstance(got, list) else str(got or "")
                head = a["values"][0][:10]
                if head and head in got_s:
                    ok(f"{a['slot']} 回填成功")
                else:
                    fail(f"{a['slot']} 回填失败（期望含「{head}」，实际「{got_s[:40]}」）")
            dups = [i.get("text") for i in evs if i.get("type") == "status" and "已记录" in str(i.get("text"))]
            check(bool(dups), "有「已记录 N 项」状态提示", "没有回填确认提示")

    # ---------- 补几轮直到 ready ----------
    print("\n[3] 主动追问（补到 ready）")
    rounds = 0
    while rounds < 4:
        st = get_project(pid)
        prd = st["project"].get("prd") or {}
        if prd.get("_slots", {}).get("success_metrics"):
            pass
        q2 = None
        for m in reversed(st.get("messages") or []):
            if m.get("kind") == "questions":
                q2 = m.get("payload") or {}
                break
        if q2 and q2.get("ready_for_prd"):
            ok(f"第 {rounds} 轮后 ready_for_prd=true")
            break
        cur = (q2 or {}).get("questions") or []
        if not cur:
            warn("没有待答问题，跳出")
            break
        ans = []
        fill = {
            "problem": "每周处理量约 100 份，人工耗时很长",
            "users": "产品和研发团队，共 8 人",
            "core_actions": ["自动处理", "生成结果"],
            "delivery_form": "网页，浏览器里直接用",
            "success_metrics": ["准确率 90%"],
            "constraints": "预算 5 万以内",
            "non_goals": ["不做移动端"],
            "status_quo": "现在人工做",
        }
        for x in cur:
            s = x.get("slot")
            if s and fill.get(s):
                ans.append({"slot": s, "values": [fill[s]]})
        if not ans:
            evs = turn(pid, "按你建议的来")
        else:
            evs = turn(pid, "补充", answers=ans)
        if errs_of(evs):
            fail(f"追问轮报错：{errs_of(evs)[0][:80]}")
            break
        rounds += 1
    else:
        warn(f"{rounds} 轮后仍未 ready")

    # ---------- 阶段 2：PRD ----------
    print("\n[4] PRD 生成")
    evs = turn(pid, "可以，出 PRD", action="gen_prd")
    e = errs_of(evs)
    if e:
        fail(f"PRD 生成报错：{e[0][:100]}")
        return
    prd = last_payload(evs, "prd") or get_project(pid)["project"].get("prd") or {}
    check(bool(prd.get("title")), f"有标题：{str(prd.get('title'))[:20]}", "没标题")
    check(bool(prd.get("one_liner")), "有一句话定位", "没有 one_liner")
    check(bool(prd.get("problem_statement")), "有问题陈述", "没有 problem_statement")
    feats = prd.get("mvp_features") or []
    check(len(feats) >= 3, f"{len(feats)} 个功能", "功能太少")
    check(all(f.get("priority") for f in feats) if feats else False,
          "功能都有优先级", "有功能缺优先级")
    mets = prd.get("metrics") or []
    check(len(mets) >= 2, f"{len(mets)} 个指标", "指标太少")
    check(all(m.get("how") for m in mets) if mets else False,
          "指标都有测量方法", "有指标缺测法")
    cont = prd.get("data_contract") or []
    check(len(cont) >= 2, f"{len(cont)} 个数据实体", "数据契约太少")
    check(bool(prd.get("non_goals")), "有非目标", "没有 non_goals")
    check(bool(prd.get("workflows")), "有业务流程", "没有 workflows")

    # ---------- 阶段 3：方案 ----------
    print("\n[5] 方案生成（含双路检索）")
    evs = turn(pid, "可以，出方案", action="gen_blueprint")
    e = errs_of(evs)
    if e:
        fail(f"方案生成报错：{e[0][:100]}")
        return
    bp = last_payload(evs, "blueprint") or get_project(pid)["project"].get("blueprint") or {}
    nodes = bp.get("nodes") or []
    edges = bp.get("edges") or []
    check(len(nodes) >= 6, f"{len(nodes)} 个流程节点", "节点太少")
    check(len(edges) >= 5, f"{len(edges)} 条连线", "连线太少")
    opts = bp.get("tech_options") or []
    check(len(opts) >= 2, f"{len(opts)} 层技术选型", "选型太少")
    check(all(len(o.get("options") or []) >= 2 for o in opts) if opts else False,
          "每层至少 2 个候选", "有层候选不足")
    # 检索结果（消息 kind 是 'web'，不是 'search'）
    search_res = []
    for m in (get_project(pid).get("messages") or []):
        if m.get("kind") == "web":
            search_res = (m.get("payload") or {}).get("results") or []
    if search_res:
        n_lib = sum(1 for r in search_res if r.get("source") == "lib")
        n_ext = len(search_res) - n_lib
        ok(f"检索到 {len(search_res)} 条（库内 {n_lib} / 外部 {n_ext}）")
        if n_lib == 0:
            warn("没有复用库内资料")
        rrf_tags = [r.get("from") for r in search_res if r.get("from")]
        if rrf_tags:
            ok(f"RRF 标签生效：{set(rrf_tags)}")
    else:
        warn("没找到检索结果记录")

    # ---------- 阶段 4：对齐 ----------
    print("\n[6] 对齐")
    evs = turn(pid, "方案可以，就用推荐的")
    e = errs_of(evs)
    if e:
        fail(f"对齐报错：{e[0][:100]}")
    st = get_project(pid)["project"]
    check(st.get("stage") in ("aligned", "blueprint"), f"stage={st.get('stage')}", "stage 异常")

    # ---------- 阶段 5：落地包 ----------
    print("\n[7] 落地包（含自检 + 交叉评审）")
    evs = turn(pid, "开始生成落地包", action="execute")
    e = errs_of(evs)
    if e:
        fail(f"落地包报错：{e[0][:100]}")
        return
    ex = last_payload(evs, "exec") or get_project(pid)["project"].get("exec") or {}
    check(bool(ex.get("milestones")), f"{len(ex.get('milestones') or [])} 个里程碑", "没里程碑")
    check(len(ex.get("tasks") or []) >= 5, f"{len(ex.get('tasks') or [])} 条任务", "任务太少")
    check(len(ex.get("api_spec") or []) >= 3, f"{len(ex.get('api_spec') or [])} 个接口", "接口太少")
    check(bool(ex.get("acceptance")), f"{len(ex.get('acceptance') or [])} 条验收标准", "没验收标准")
    check(len(ex.get("code_samples") or []) >= 1, f"{len(ex.get('code_samples') or [])} 段代码", "没代码骨架")

    v = ex.get("_verify")
    if v:
        ok(f"自检已执行：error={v.get('errors')} warn={v.get('warns')}")
        if v.get("errors"):
            warn(f"自检有 {v['errors']} 个阻塞项")
            for i in (v.get("issues") or [])[:2]:
                if i.get("level") == "error":
                    warn(f"  {i.get('code')} {i.get('where','')[:30]}: {i.get('detail','')[:50]}")
    else:
        fail("没有自检结果（_verify 缺失）")

    rv = ex.get("_review")
    if rv and rv.get("ok"):
        ok(f"交叉评审已执行：high={rv.get('high')} 冲突={len(rv.get('conflicts') or [])}")
    else:
        warn("没有交叉评审结果")

    # ---------- 交付文件 ----------
    print("\n[8] 交付文件")
    files = []
    for ev in evs:
        if ev.get("type") == "files":
            files = ev.get("paths") or []
    check(len(files) >= 4, f"生成 {len(files)} 个文件", "文件太少")
    for f in files[:6]:
        print(f"      · {f}")

    # ---------- 导出接口 ----------
    print("\n[9] 导出接口")
    for kind in ("prd", "blueprint", "exec"):
        try:
            with httpx.Client(timeout=60, trust_env=False) as c:
                r = c.get(f"{BASE}/api/projects/{pid}/export/{kind}")
            if r.status_code == 200 and len(r.text) > 100:
                ok(f"导出 {kind}：{len(r.text)} 字符")
            else:
                fail(f"导出 {kind} 失败：{r.status_code}")
        except Exception as ex2:  # noqa: BLE001
            fail(f"导出 {kind} 异常：{type(ex2).__name__}")

    # ---------- 架构接口 ----------
    print("\n[10] 架构接口")
    try:
        with httpx.Client(timeout=60, trust_env=False) as c:
            a = c.get(f"{BASE}/api/architecture").json()
        check(a.get("ok"), f"架构文档 {len(a.get('markdown',''))} 字符", "架构接口异常")
        check(len(a.get("mermaid") or []) >= 2, f"{len(a.get('mermaid') or [])} 张图", "图不够")
        check(a.get("rule_count", 0) >= 10, f"{a.get('rule_count')} 条规则", "规则数异常")
    except Exception as ex2:  # noqa: BLE001
        fail(f"架构接口异常：{type(ex2).__name__}")

    elapsed = time.time() - t0
    print(f"\n  耗时 {elapsed:.0f}s")


def main() -> int:
    print("=" * 72)
    print("综合测试：3 个不同类型的产品，跑完整五阶段")
    print("=" * 72)

    for tag, idea in IDEAS:
        try:
            run_one(tag, idea)
        except Exception as e:  # noqa: BLE001
            fail(f"任务 {tag} 崩溃：{type(e).__name__}: {str(e)[:120]}")

    print(f"\n{'='*72}")
    print(f"结果：{len(FAILS)} 个失败，{len(WARNS)} 个警告")
    if FAILS:
        print("\n失败项：")
        for f in FAILS:
            print(f"  ✗ {f}")
    if WARNS:
        print("\n警告项：")
        for w in WARNS:
            print(f"  ⚠ {w}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
