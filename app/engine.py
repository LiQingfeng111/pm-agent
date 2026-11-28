"""五阶段状态机引擎：澄清 → PRD → 蓝图 → 对齐 → 执行。全部以事件流输出。"""
from __future__ import annotations

import copy
import json
import re
from typing import Any, AsyncIterator

from . import context, prompts, review, trace, verify
from .config import STAGE_LABELS, settings
from .llm import LLMError, llm
from .search import compact_results, deep_search
from .store_pg import PgStore
from .vector_service import VectorService


class Engine:
    def __init__(self, store: PgStore):
        self.store = store
        self.vectors = VectorService(store)

    # ================= 公共工具 =================

    def _project(self, pid: str) -> dict:
        p = self.store.get_project(pid)
        if not p:
            raise KeyError(f"项目不存在：{pid}")
        return p

    def _history_text(self, pid: str, limit: int = 24) -> str:
        """拼对话历史，供澄清阶段参考。

        隔离原则（重要）：
        澄清阶段要判断的是「用户到底想要什么产品」，所以只该看
        用户说的话 + PM 的追问，不该混入其他阶段产生的中间产物。

        实测踩过的坑：不加筛选时，以下内容会被塞进来，污染判断 ——
        - kind='web'（联网检索结果）：里面是外部网页标题，
          比如搜到「AI 工单自动分类 派单 客服 ticket triage」，
          模型可能误以为用户提过这些词
        - kind='blueprint'（方案）：技术细节（classify_ticket、/api/...）
        - kind='exec'（落地包）：任务拆解细节

        这些都跟「澄清需求」无关，反而会干扰话题判断。
        所以只保留对话性质的消息：questions / text。
        """
        KEEP_KINDS = {"questions", "text"}
        msgs = self.store.list_messages(pid, limit=limit)
        lines: list[str] = []
        for m in msgs:
            kind = m.get("kind")
            if kind not in KEEP_KINDS:
                continue
            # 纯状态提示没有信息量
            if kind == "note":
                continue
            who = "用户" if m["role"] == "user" else "PM"
            text = m.get("plain") or ""
            if not text:
                p = m.get("payload") or {}
                text = (p.get("reply") or p.get("understanding") or "")[:400]
            if text:
                lines.append(f"{who}：{text[:600]}")
        return "\n".join(lines[-20:])

    @staticmethod
    def _ev_status(text: str) -> dict:
        return {"type": "status", "text": text}

    def _ev_state(self, p: dict) -> dict:
        return {
            "type": "state",
            "project": {
                "id": p["id"],
                "title": p["title"],
                "idea": p["idea"],
                "stage": p["stage"],
                "completeness": p["completeness"],
                "turn": p["turn"],
                "memory": p.get("memory") or [],
                "prd": p.get("prd") or {},
                "blueprint": p.get("blueprint") or {},
                "exec": p.get("exec") or {},
                "stack": p.get("stack") or {},
            },
        }

    # ================= 1. 澄清 =================

    async def _analyze(self, p: dict, user_text: str) -> dict:
        prd = p.get("prd") or {}
        slots = prd.get("_slots") or {}
        # 历史口径变更：让模型知道哪些数字已经被用户改过，
        # 避免它把旧数字又"恢复"回来
        changes = prd.get("_changes") or []
        change_block = ""
        if changes:
            lines = [f"- {c['slot']}：{c['from']} → {c['to']}" for c in changes[-5:]]
            change_block = (
                "\n\n【历史口径变更】（用户已明确改过，不要用回旧值）：\n"
                + "\n".join(lines)
            )
        user = f"""产品原始想法：{p['idea']}

已确认的需求槽位（可能为空）：
{prompts.fmt_json(slots)}{change_block}

长期记忆（用户偏好与硬约束）：
{chr(10).join(p.get('memory') or []) or '（暂无）'}

最近对话：
{self._history_text(p['id']) or '（首轮）'}

用户刚才说的话：
{user_text or '（用户点了「开始澄清」，还没说话）'}

请完成本轮澄清分析。"""
        return await llm.chat_json(prompts.DISCOVERY_SYSTEM, user, temperature=0.3,
                                  purpose="① 澄清：分析需求、生成追问")

    async def stage_discovery(
        self, pid: str, user_text: str, answers: list[dict] | None = None,
    ) -> AsyncIterator[dict]:
        p = self._project(pid)
        yield self._ev_status("产品经理正在拆解你的需求…")

        # 话题冲突的判定：完全交给模型，不注入向量相似度提示。
        #
        # 曾经的做法是把「本轮说法与核心需求的向量相似度」作为提示喂给模型。
        # 做了 A/B 实测（scripts/test_drift_ab.py，9 个用例含换话题/补充/边界）：
        #
        #     带向量提示： 9/9 正确
        #     不带提示：   9/9 正确
        #
        # 完全一样。说明模型凭对话历史就能准确判断，向量分数对它没有增益。
        #
        # 而且这个分数本身不可靠：实测同话题补充（0.56~0.72）与
        # 换话题（0.56~0.63）区间重叠，分界带 -0.068。
        # 给一个测不准的数字，反而有误导风险。
        #
        # 所以直接去掉 —— 少一次 embed 调用，少一处误导源。
        # 判定依据全部来自对话上下文（DISCOVERY_SYSTEM 里已有完整规则）。

        try:
            data = await self._analyze(p, user_text)
        except LLMError as e:
            yield {"type": "error", "text": f"模型调用失败：{e}"}
            return

        slots = data.get("slots") or {}
        completeness = int(max(0, min(100, data.get("completeness") or 0)))
        questions = [q for q in (data.get("questions") or []) if isinstance(q, dict)][:3]
        understanding = (data.get("understanding") or "").strip()
        reply = (data.get("reply") or "").strip()
        # 「我的理解」只在 reply 没有覆盖它时才单独展示，避免同段话说两遍
        if understanding and reply:
            head = understanding[:14]
            if head and head in reply:
                understanding = ""
        if not reply:
            reply = understanding
            understanding = ""
        memory_add = [m for m in (data.get("memory_add") or []) if isinstance(m, str)]
        conflict = bool(data.get("topic_conflict"))

        prd = p.get("prd") or {}
        # 深拷贝本轮改动前的槽位快照，用于后面检测口径变化。
        # 必须深拷贝：prd 是 p["prd"] 的引用，后面 prd["_slots"] = slots
        # 会直接改到同一个对象上，浅拷贝拿不到旧值。
        _slots_snapshot = copy.deepcopy(prd.get("_slots") or {})
        # 话题冲突时保住原槽位，避免被新话题静默覆盖
        if not conflict:
            # ---- 关键：用户的结构化答案优先，模型不许改写 ----
            # 模型会在同一轮返回它自己总结的 slots（措辞更"规范"），
            # 如果直接覆盖，用户原话就被悄悄改掉了 ——
            # 实测「我们法务组 5 个人」被改成「法务组 5 人」，
            # 「做成网页，法务上传 PDF」被改成「网页」。
            # 用户明确选择/填写的内容必须原样保留。
            model_slots = slots or {}
            prev_slots = prd.get("_slots") or {}
            merged = {**prev_slots, **model_slots}
            # 把这轮传上来的 answers 再盖一次，确保原文不被冲掉
            for a in (answers or []):
                if not isinstance(a, dict):
                    continue
                s = str(a.get("slot") or "").strip()
                if not s:
                    continue
                vals = a.get("values") or a.get("value") or []
                if isinstance(vals, str):
                    vals = [vals]
                vals = [str(v).strip() for v in vals if str(v).strip()]
                if not vals:
                    continue
                if s in self.LIST_SLOTS:
                    cur = merged.get(s) or []
                    if isinstance(cur, str):
                        cur = [cur] if cur.strip() else []
                    # 去重：如果模型已用不同措辞表达了同一件事，跳过用户原文
                    # （实测模型会把「召回率要到 95%」重写成「召回率 ≥95%」，
                    #  直接追加会让同一指标出现两遍）
                    def similar(a: str, b: str) -> bool:
                        la, lb = len(a or ""), len(b or "")
                        if not la or not lb:
                            return False
                        # 短串包含长串，或数字集合高度重合，视为重复
                        if a in b or b in a:
                            return True
                        na = {c for c in a if c.isdigit()}
                        nb = {c for c in b if c.isdigit()}
                        return bool(na) and na == nb and min(la, lb) / max(la, lb) > 0.4

                    keep = [v for v in vals
                            if not any(similar(v, c) for c in cur)]
                    merged[s] = list(dict.fromkeys([*cur, *keep]))
                else:
                    merged[s] = vals[0] if len(vals) == 1 else "；".join(vals)
            slots = merged
            prd["_slots"] = slots

        # ---- 口径变化检测：同一槽位的数字被改写时留痕 ----
        #
        # 用户常会说错再改口：「一共服务 100 个人」→「说错了，是 100000 人」。
        # 实测模型多数情况能自己正确覆盖（把 100 人改成 10 万人），
        # 但那是模型自觉，不是系统保证。这里加一道代码兜底：
        # 检测槽位里的数字是否被替换，记进 _changes 供追溯，
        # 并在回复里明确告知用户"已经按新数字改了"，避免旧数字残留。
        #
        # 注意：必须用 deepcopy 存旧值。prd 是 p["prd"] 的引用，
        # 上面 prd["_slots"] = slots 之后，直接取 prd["_slots"] 拿到的
        # 是同一份对象，永远等于新值 —— 之前这么写导致检测从不触发。
        changes = list(prd.get("_changes") or [])
        NUM = re.compile(r"\d[\d,\.]*")

        for key, new_val in slots.items():
            if key.startswith("_"):
                continue
            old_val = _slots_snapshot.get(key)
            if old_val is None:
                continue
            old_text = ("、".join(map(str, old_val))
                        if isinstance(old_val, list) else str(old_val or ""))
            new_text = ("、".join(map(str, new_val))
                        if isinstance(new_val, list) else str(new_val or ""))
            if not old_text.strip() or not new_text.strip():
                continue
            if old_text == new_text:
                continue
            old_nums = set(NUM.findall(old_text))
            new_nums = set(NUM.findall(new_text))
            if not old_nums or not new_nums or old_nums == new_nums:
                continue
            # 数字变了 → 记一条变更
            gone = old_nums - new_nums
            added = new_nums - old_nums
            if gone or added:
                changes.append({
                    "slot": key,
                    "from": "、".join(sorted(gone)) or old_text[:40],
                    "to": "、".join(sorted(added)) or new_text[:40],
                    "old": old_text[:120],
                    "new": new_text[:120],
                })
                print(f"[engine] 口径变化 {key}: {gone} → {added}")

        if changes:
            prd["_changes"] = changes[-20:]  # 只留最近 20 条

            # 如果模型这轮没主动提这件事，补一句告知，避免用户以为旧数字还在
            said = (reply or "") + (understanding or "")
            mentioned = any(x in said for x in [*list(
                {n for c in changes[-3:] for n in [c["to"], c["from"]]}
            )])
            if not mentioned and changes:
                last = changes[-1]
                note = (f"\n\n（已按最新说法更新「{last['slot']}」的数字："
                        f"{last['from']} → {last['to']}，之前的数值不再采用。）")
                reply = (reply or "") + note

        # ---- 收尾条件校验：不让模型过早放行 ----
        # 模型有时会在信息还缺的情况下给 ready_for_prd=true，
        # 这里用代码做一次硬校验，缺关键项就强制继续问。
        REQUIRED = {
            "problem": "要解决的具体问题",
            "users": "谁会用它",
            "core_actions": "Agent 具体替人做什么",
            "delivery_form": "交付形态",
            "success_metrics": "可量化的验收标准",
        }

        def slot_filled(v) -> bool:
            if isinstance(v, list):
                return any(str(x).strip() for x in v)
            return bool(v and str(v).strip())

        missing = [label for key, label in REQUIRED.items() if not slot_filled(slots.get(key))]
        has_boundary = slot_filled(slots.get("constraints")) or slot_filled(slots.get("non_goals"))

        can_finish = not missing and has_boundary
        ready = bool(data.get("ready_for_prd")) and not conflict and can_finish

        # 模型说 ready 但代码判断还缺 → 驳回，并让它补问
        if data.get("ready_for_prd") and not can_finish and not conflict:
            lack = missing + ([] if has_boundary else ["明确的边界（不做什么）"])
            print(f"[engine] 驳回过早的 ready：还缺 {lack}")
            ready = False
            # 如果模型这轮没给问题，构造兜底追问，避免对话卡住
            if not questions:
                target = lack[0]
                questions = [{
                    "id": "auto",
                    "slot": next((k for k, v in REQUIRED.items() if v == target), ""),
                    "question": f"还差一项关键信息：{target}。能具体说说吗？",
                    "why": "这一项会直接决定 PRD 里的功能边界和验收标准",
                    "plain": "不用写技术细节，用你平时说的话讲清楚就行",
                    "options": ["我来描述一下", "你先给几个例子我挑", "这项暂时不确定"],
                }]
                reply = (reply or "") + f"\n\n（还缺：{'、'.join(lack)}）"

        # ---- 防止对已填槽位重复追问 ----
        # 实测问题：模型认为用户的答案"太笼统"，会连续 4 轮问同一个槽位，
        # 用户每轮都答了、槽位也填进去了，但模型还是要再问，形成死循环。
        #
        # 关键点：不能只看"槽位有没有值" —— 模型每轮都会自己填 slots，
        # 首轮就给 problem/users 兜底猜一个值。用那个值判断会把首轮问题
        # 全过滤掉（实测踩过：首轮返回 0 个问题）。
        #
        # 所以只认「用户亲自答过」的槽位：把 answers 里出现过的 slot
        # 记进 _answered，只对这些做去重。
        answered: set[str] = set(prd.get("_answered") or [])
        for a in (answers or []):
            if isinstance(a, dict) and a.get("slot"):
                answered.add(str(a["slot"]).strip())

        ASK_AGAIN_LIMIT = 1
        ask_counts: dict[str, int] = (prd.get("_ask_counts") or {})

        kept_qs = []
        for q in questions:
            s = str(q.get("slot") or "").strip()
            # 没标 slot，或用户没亲自答过 → 照常问
            if not s or s not in answered:
                kept_qs.append(q)
                continue
            # 用户答过这个槽位，看已追问几次
            n = int(ask_counts.get(s, 0))
            if n < ASK_AGAIN_LIMIT:
                kept_qs.append(q)
                ask_counts[s] = n + 1
            else:
                print(f"[engine] 跳过重复追问：{s}（用户已答，且追问过 {n} 次）")

        if len(kept_qs) != len(questions):
            questions = kept_qs
            prd["_ask_counts"] = ask_counts
            prd["_answered"] = list(answered)
            # 问题全被过滤 + 关键项都齐了 → 直接放行
            if not questions and not conflict and can_finish:
                ready = True
                print("[engine] 已填槽位不再追问，自动放行 ready")

        self.store.update_project(
            pid, prd_json=prd, completeness=completeness,
            turn=p["turn"] + 1,
            title=p["title"] if p["turn"] > 0 else (data.get("understanding") or p["title"])[:30],
        )
        if memory_add:
            self.store.append_memory(pid, memory_add)
            # 新记忆立刻补向量，供后续轮次语义召回
            try:
                await self.vectors.index_project_memories(pid)
            except Exception as e:  # noqa: BLE001
                print(f"[engine] 记忆向量化失败：{e}")

        # 首轮把当前说法记成话题基线（后续靠它算漂移）
        if p["turn"] == 0 and not conflict:
            try:
                base = (understanding or reply or p["idea"])[:500]
                await self.vectors.update_topic(pid, base)
            except Exception as e:  # noqa: BLE001
                print(f"[engine] 话题基线写入失败：{e}")

        msg = self.store.add_message(
            pid, "assistant", "questions",
            {
                "reply": reply or understanding,
                "understanding": understanding,
                "slots": prd.get("_slots") or slots,
                "missing": data.get("missing") or [],
                "ready_for_prd": ready,
                "topic_conflict": conflict,
                "questions": questions,
                "completeness": completeness,
            },
            plain=reply or understanding,
        )
        yield {"type": "message", "message": msg}
        yield self._ev_state(self._project(pid))

        if ready:
            yield {
                "type": "note",
                "text": "需求已经足够清晰，可以直接出 PRD 草稿了。也可以再补充几句再生成。",
                "action": "gen_prd",
            }

    # ================= 2. PRD =================

    async def stage_prd(self, pid: str, user_text: str = "") -> AsyncIterator[dict]:
        p = self._project(pid)
        slots = (p.get("prd") or {}).get("_slots") or {}
        prev = {k: v for k, v in (p.get("prd") or {}).items() if not k.startswith("_")}
        history = context.history_block(self.store.list_messages(pid, limit=40))

        yield self._ev_status("正在起草 PRD（需求文档）…")

        # PRD 阶段也做一次检索：让指标有行业依据，而不是凭空编数字。
        # 只查基准类信息，不做产品调研（那是方案阶段的事）。
        benchmark_text = ""
        try:
            yield self._ev_status("正在查行业基准…")
            title = (slots.get("problem") or p["idea"])[:40]
            bq = [
                f"{title} 行业指标 基准",
                f"{title} 效率 准确率 业界水平",
            ]
            bundle = await deep_search(bq, settings.SEARCH_TOP_K, read_pages=1)
            benchmark_text = bundle.get("text", "")[:3000]
            _tr = trace.get()
            if _tr:
                _tr.write("search", stage="② PRD 行业基准", queries=bq,
                          hits=len(bundle.get("results") or []),
                          results=bundle.get("results") or [],
                          text=benchmark_text)
        except Exception as e:  # noqa: BLE001
            print(f"[engine] PRD 基准检索失败（不影响生成）：{e}")

        user = context.fit("prd", {
            "产品原始想法": p["idea"],
            "需求澄清结论": prompts.fmt_json(slots),
            "用户历史要求（含明确排除项，必须体现在 non_goals）": history or "（无）",
            "长期记忆（用户偏好与硬约束）": (
                chr(10).join(p.get("memory") or []) or "（暂无）"
            ),
            "行业基准参考（用于校准指标，可忽略不相关内容）":
                benchmark_text or "（未检索到，指标需标注为待确认）",
            "上一版 PRD（如为空则是首版）": prompts.fmt_json(prev) if prev else "（首版）",
            "本轮补充或修改意见": user_text or "（无，按澄清结论直接成稿）",
        }) + """

请输出完整 PRD。若是迭代，务必落实用户的修改意见，未被要求改动的部分保持不变。

特别注意：
- 用户历史里提到「不做/不要/排除」的内容，必须写进 non_goals
- 用户说过的具体数字（数量、比例、时长）必须原样使用，不要改写或估算
- 你自己补充的基线数字，在 target 字段末尾注明「（建议值，待确认）」
- 参考了行业基准的数字，在 how 字段里说明依据来源"""
        try:
            data = await llm.chat_json(prompts.PRD_SYSTEM, user, temperature=0.35, max_tokens=5000,
                                      purpose="② PRD：生成需求文档")
        except LLMError as e:
            yield {"type": "error", "text": f"PRD 生成失败：{e}"}
            return

        data["_slots"] = slots

        # ---- PRD 生成后立刻做自洽性检查 ----
        # 不等落地阶段。实测这两类问题原来要到交叉评审才被发现，
        # 那时 PRD 已定稿：
        #   - 指标数学矛盾：逐题 90% 却要求整份通过率 70%（0.9^10≈35%）
        #   - P0 功能落进非目标范围
        # 现在生成完就查，有问题当场告诉用户。
        prd_report = None
        try:
            prd_report = verify.check_prd_only(data)
            if prd_report.issues:
                print(f"[engine] PRD 自洽检查：{len(prd_report.errors)} error, "
                      f"{len(prd_report.warns)} warn")
        except Exception as e:  # noqa: BLE001
            print(f"[engine] PRD 自洽检查失败（不影响生成）：{e}")

        if prd_report and prd_report.errors:
            data["_verify"] = prd_report.to_dict()

        ver = self.store.add_version(pid, "prd", data, note=user_text[:120] or "初稿")
        self.store.update_project(pid, prd_json=data, stage="prd")
        if data.get("title"):
            self.store.update_project(pid, title=str(data["title"])[:40])

        self.store.append_memory(pid, [f"产品定位：{data.get('one_liner','')}"[:120]])

        msg = self.store.add_message(
            pid, "assistant", "prd",
            {"prd": data, "version": ver, "note": user_text[:200],
             "verify": prd_report.to_dict() if prd_report else None},
            plain=f"PRD v{ver}：{data.get('one_liner','')}",
        )
        yield {"type": "message", "message": msg}

        # 有阻塞级自洽问题就明确提示，别让用户以为没问题
        if prd_report and prd_report.errors:
            bad = prd_report.errors
            yield {
                "type": "note",
                "text": f"⚠️ PRD 里发现 {len(bad)} 处自相矛盾，建议先改："
                        + "；".join(i.detail[:60] for i in bad[:2]),
                "action": "gen_blueprint",
            }

        yield self._ev_state(self._project(pid))
        yield {
            "type": "note",
            "text": f"PRD v{ver} 已生成。看完可以直接说「改哪里」，我再出 v{ver + 1}；没问题就进入方案设计。",
            "action": "gen_blueprint",
        }

    # ================= 3. 蓝图 =================

    async def stage_blueprint(self, pid: str, user_text: str = "") -> AsyncIterator[dict]:
        p = self._project(pid)
        prd = {k: v for k, v in (p.get("prd") or {}).items() if not k.startswith("_")}
        if not prd:
            yield {"type": "error", "text": "还没有 PRD，先出 PRD 再设计方案。"}
            return
        prev = {k: v for k, v in (p.get("blueprint") or {}).items() if not k.startswith("_")}
        # 历史贯穿：方案阶段也要知道用户之前明确要求/排除过什么
        history = context.history_block(self.store.list_messages(pid, limit=40))

        # --- 联网调研 ---
        yield self._ev_status("正在联网检索同类产品与技术选型…")
        web_text = ""
        web_results: list[dict] = []
        try:
            plan = await llm.chat_json(
                prompts.SEARCH_PLAN_SYSTEM,
                f"产品 PRD 摘要：{prd.get('one_liner','')}\n核心能力：{[f.get('name') for f in prd.get('mvp_features', [])][:8]}",
                temperature=0.3, max_tokens=400,
                purpose="③ 方案：生成检索关键词",
            )
            queries = [q for q in (plan.get("queries") or []) if isinstance(q, str)][:3]
            if not queries:
                queries = [f"{prd.get('title','AI Agent')} 同类产品", "AI agent 技术选型 2025"]
        except LLMError:
            queries = [f"{prd.get('title','AI Agent')} 同类产品", "大模型 Agent 技术选型"]

        bundle = await deep_search(queries, settings.SEARCH_TOP_K, read_pages=2)
        web_text = bundle.get("text", "")
        web_results = bundle.get("results", [])[:8]
        _tr = trace.get()
        if _tr:
            _tr.write("search", stage="③ 方案技术调研", queries=queries,
                      hits=len(bundle.get("results") or []),
                      results=bundle.get("results") or [],
                      text=web_text)

        # 语义复用：以前抓过的相近资料直接补充进来，减少重复抓取与重复推理
        reused: list[dict] = []
        try:
            await self.vectors.index_search_results()
            for q in queries[:2]:
                reused.extend(await self.vectors.search_hits(q, limit=4))
            # 去重（同一 url 只留最高分）
            seen: dict[str, dict] = {}
            for r in reused:
                u = r.get("url", "")
                if u and (u not in seen or float(r.get("score") or 0) > float(seen[u].get("score") or 0)):
                    seen[u] = r
            reused = sorted(seen.values(), key=lambda x: float(x.get("score") or 0), reverse=True)[:5]
            if reused:
                extra = "\n\n【历史抓取过的相关资料（语义匹配，可直接参考）】\n" + "\n".join(
                    f"- [{r.get('score', 0):.3f}] {r.get('title', '')} {r.get('url', '')}"
                    for r in reused
                )
                web_text += extra
        except Exception as e:  # noqa: BLE001
            print(f"[engine] 语义复用检索结果失败：{e}")
        if web_results:
            msg = self.store.add_message(
                pid, "assistant", "web",
                {"queries": queries, "results": compact_results(web_results, 8),
                 "summary": f"检索到 {len(web_results)} 条参考，用于支撑选型判断（可点开核对）。"},
                plain=f"联网检索：{'；'.join(queries)}",
            )
            yield {"type": "message", "message": msg}

        yield self._ev_status("正在画工作流图…")
        ctx = context.fit("blueprint", {
            "PRD（方案必须支撑全部 P0 功能）": prompts.fmt_json(context.prd_for_blueprint(prd)),
            "用户历史要求（含明确排除项，方案里不要出现）": history or "（无）",
            "联网检索到的同行做法与技术现状（仅作参考，与本项目不符可忽略）":
                web_text or "（检索无结果，按你的经验判断）",
            "用户对此方案的要求或修改意见": user_text or "（无）",
            "上一版工作流（如为空则是首版）": (
                prompts.fmt_json({
                    "summary": prev.get("summary"),
                    "nodes": prev.get("nodes"),
                    "edges": prev.get("edges"),
                }) if prev.get("nodes") else "（首版）"
            ),
        })

        graph: dict = {}
        try:
            graph = await llm.chat_json(
                prompts.BLUEPRINT_GRAPH_SYSTEM,
                ctx + "\n\n请输出工作流图。", temperature=0.4, max_tokens=7000,
                purpose="③ 方案：画工作流图",
            )
        except LLMError as e:
            yield {"type": "error", "text": f"工作流生成失败：{e}"}

        yield self._ev_status("正在比对技术选型…")
        ctx2 = context.fit("blueprint", {
            "PRD 摘要": prompts.fmt_json({
                "one_liner": prd.get("one_liner"),
                "mvp_features": prd.get("mvp_features"),
                "data_contract": prd.get("data_contract"),
                "non_goals": prd.get("non_goals"),
            }),
            "工作流摘要": graph.get("summary") or prev.get("summary") or "",
            "架构风格": graph.get("architecture_style") or prev.get("architecture_style") or "",
            "用户历史要求": history or "（无）",
            "联网检索到的技术现状": web_text or "（无）",
            "用户对此方案的要求或修改意见": user_text or "（无）",
            "上一版选型（如为空则是首版）": (
                prompts.fmt_json(prev.get("tech_options"))
                if prev.get("tech_options") else "（首版）"
            ),
        })
        stack_part: dict = {}
        try:
            stack_part = await llm.chat_json(
                prompts.BLUEPRINT_STACK_SYSTEM,
                ctx2 + "\n\n请输出技术选型与排期。", temperature=0.4, max_tokens=7000,
                purpose="③ 方案：技术选型与排期",
            )
        except LLMError as e:
            yield {"type": "error", "text": f"技术选型生成失败：{e}"}

        if not graph and not stack_part:
            yield {"type": "error", "text": "方案生成失败，请重试或换个说法。"}
            return

        data = {
            "summary": graph.get("summary") or prev.get("summary") or "",
            "architecture_style": graph.get("architecture_style") or prev.get("architecture_style") or "",
            "nodes": graph.get("nodes") or prev.get("nodes") or [],
            "edges": graph.get("edges") or prev.get("edges") or [],
            "tech_options": stack_part.get("tech_options") or prev.get("tech_options") or [],
            "phases": stack_part.get("phases") or prev.get("phases") or [],
            "risks": stack_part.get("risks") or prev.get("risks") or [],
            "effort": stack_part.get("effort") or prev.get("effort") or "",
        }

        data = self._sanitize_graph(data)
        data["_web"] = [{"title": r.get("title"), "url": r.get("url")} for r in web_results]
        if reused:
            data["_reused"] = [
                {"title": r.get("title"), "url": r.get("url"),
                 "score": round(float(r.get("score") or 0), 3)}
                for r in reused
            ]
        data = self._sanitize_stack(data)
        ver = self.store.add_version(pid, "blueprint", data, note=user_text[:120] or "初稿")

        rec_stack = {
            opt["layer"]: opt.get("recommended")
            for opt in (data.get("tech_options") or [])
            if isinstance(opt, dict) and opt.get("layer")
        }
        # 保留用户已手动改过的选择；只有在那一层没有有效选择时才采用新推荐值
        old_stack = p.get("stack") or {}
        valid_names = {
            opt["layer"]: {o["name"] for o in (opt.get("options") or [])}
            for opt in (data.get("tech_options") or []) if isinstance(opt, dict)
        }
        stack: dict[str, str] = {}
        for layer, rec in rec_stack.items():
            prev = old_stack.get(layer)
            stack[layer] = prev if prev in (valid_names.get(layer) or set()) else rec
        self.store.update_project(pid, blueprint_json=data, stack_json=stack, stage="blueprint")

        msg = self.store.add_message(
            pid, "assistant", "blueprint",
            {"blueprint": data, "version": ver},
            plain=f"方案 v{ver}：{data.get('summary','')}",
        )
        yield {"type": "message", "message": msg}
        yield self._ev_state(self._project(pid))
        yield {
            "type": "note",
            "text": "选型里每层都可以点选替换，选完告诉我「按我选的定」。不满意的直接说改哪儿。",
            "action": "confirm",
        }

    @staticmethod
    def _sanitize_graph(data: dict) -> dict:
        """清洗节点/边，避免模型给出悬空边导致前端画歪。"""
        nodes = [n for n in (data.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
        ids = {str(n["id"]) for n in nodes}
        clean_nodes = []
        for i, n in enumerate(nodes):
            clean_nodes.append({
                "id": str(n.get("id") or f"n{i}"),
                "label": str(n.get("label") or "步骤")[:24],
                "type": str(n.get("type") or "agent"),
                "lane": str(n.get("lane") or "编排层")[:12],
                "desc": str(n.get("desc") or "")[:160],
            })
        edges = []
        for e in data.get("edges") or []:
            if not isinstance(e, dict):
                continue
            a, b = str(e.get("from") or ""), str(e.get("to") or "")
            if a in ids and b in ids and a != b:
                edges.append({"from": a, "to": b, "label": str(e.get("label") or "")[:30]})
        data["nodes"] = clean_nodes
        data["edges"] = edges
        if not clean_nodes:
            data["nodes"] = [
                {"id": "n1", "label": "用户输入", "type": "entry", "lane": "入口层", "desc": "接收需求"},
                {"id": "n2", "label": "澄清与规划", "type": "agent", "lane": "编排层", "desc": "拆解任务"},
                {"id": "n3", "label": "模型生成", "type": "llm", "lane": "能力层", "desc": "调用大模型"},
                {"id": "n4", "label": "结果产出", "type": "output", "lane": "数据层", "desc": "返回结果"},
            ]
            data["edges"] = [
                {"from": "n1", "to": "n2", "label": "原始需求"},
                {"from": "n2", "to": "n3", "label": "任务"},
                {"from": "n3", "to": "n4", "label": "结果"},
            ]
        return data

    @staticmethod
    def _trim_name(name: str, limit: int = 64) -> str:
        """截断技术名时避免切掉右括号导致括号不配对。**

        优先在最后的完整括号处收尾，否则按 limit 硬截。
        """
        s = str(name or "").strip()
        if len(s) <= limit:
            return s
        head = s[:limit]
        if head.count("（") > head.count("）"):
            cut = head.rfind("（")
            if cut > 8:
                return head[:cut].rstrip() + "…"
        if head.count("(") > head.count(")"):
            cut = head.rfind("(")
            if cut > 8:
                return head[:cut].rstrip() + "…"
        return head.rstrip() + "…"

    @staticmethod
    def _sanitize_stack(data: dict) -> dict:
        """规整选型：保证 recommended 一定落在 options 内，fit 转成 0-100 整数。"""
        layers: list[dict] = []
        for raw in data.get("tech_options") or []:
            if not isinstance(raw, dict):
                continue
            layer = str(raw.get("layer") or "").strip()
            opts_in = [o for o in (raw.get("options") or []) if isinstance(o, dict) and o.get("name")]
            if not layer or not opts_in:
                continue
            opts = []
            for o in opts_in:
                try:
                    fit = int(float(o.get("fit"))) if o.get("fit") not in (None, "") else 0
                except (TypeError, ValueError):
                    fit = 0
                opts.append({
                    "name": Engine._trim_name(o["name"]),
                    "why": str(o.get("why") or "")[:260],
                    "tradeoff": str(o.get("tradeoff") or "")[:180],
                    "fit": max(0, min(100, fit)),
                })
            names = [o["name"] for o in opts]
            rec = str(raw.get("recommended") or "").strip()
            if rec not in names:
                # 模糊匹配：避免模型给了全名而我们截断过
                hit = next((n for n in names if rec and (rec in n or n.startswith(rec[:12]))), None)
                rec = hit or max(opts, key=lambda o: o["fit"])["name"]
            layers.append({"layer": layer[:20], "recommended": rec, "options": opts})
        data["tech_options"] = layers
        data["phases"] = [
            {
                "name": str(ph.get("name") or "")[:30],
                "days": ph.get("days") or 0,
                "output": str(ph.get("output") or "")[:200],
            }
            for ph in (data.get("phases") or []) if isinstance(ph, dict) and ph.get("name")
        ]
        data["risks"] = [str(r)[:200] for r in (data.get("risks") or []) if r][:6]
        return data

    # ================= 4. 对齐 =================

    async def stage_align(self, pid: str, user_text: str) -> AsyncIterator[dict]:
        p = self._project(pid)
        bp = {k: v for k, v in (p.get("blueprint") or {}).items() if not k.startswith("_")}
        yield self._ev_status("正在核对你的选型与要求…")

        user = f"""方案（含可选技术栈）：
{prompts.fmt_json({'summary': bp.get('summary'), 'tech_options': bp.get('tech_options')})}

当前用户已确认的选型（页面勾选的）：
{prompts.fmt_json(p.get('stack') or {})}

用户此前提出的硬性要求（用于判断方案是否已满足）：
{context.history_block(self.store.list_messages(pid, limit=40)) or '（无）'}

用户说的话：
{user_text}

判断规则：
1. 如果用户明确表达了「可以/就这样/按这个来/开工」这类认可，accepted=true。
2. 如果用户在话里点名了某些技术（例如「用 React」「就用 MySQL」），即使这跟页面勾选的不一致，也算 accepted=true —— 语气是拍板而非质疑。
   同时把这些点名技术写进 stack_overrides（层名 → 用户点名的技术名），并在 reply 里一句话说明你已按他的话覆盖。
3. 只有当用户在质疑或要求改方案本身（例如「这个架构太重」「流程不对」「重新设计」）时，accepted=false，并在 changes 里写清要改什么。

{proxy_schema()}"""
        try:
            data = await llm.chat_json(
                f"""{prompts.PERSONA}

你当前职责：**方案评审主持人**。判断用户对方案是否满意，并识别他亲口点名的技术选择。""",
                user, temperature=0.2, max_tokens=900,
                purpose="④ 对齐：判断是否认可方案",
            )
        except LLMError as e:
            yield {"type": "error", "text": f"评审失败：{e}"}
            return

        accepted = bool(data.get("accepted"))
        reply = data.get("reply") or ""
        overrides = {
            str(k): str(v) for k, v in (data.get("stack_overrides") or {}).items()
            if k and v
        }

        # 用户点名的技术覆盖页面勾选
        if overrides and bp.get("tech_options"):
            stack = dict(p.get("stack") or {})
            changed = []
            for layer, name in overrides.items():
                hit = next((x for x in bp["tech_options"] if x.get("layer") == layer), None)
                if not hit:
                    continue
                match = next((o for o in hit.get("options") or []
                              if name.lower() in o["name"].lower() or o["name"].lower() in name.lower()), None)
                final = match["name"] if match else name
                if stack.get(layer) != final:
                    stack[layer] = final
                    changed.append(f"{layer}={final}")
            if changed:
                self.store.update_project(pid, stack_json=stack)
                reply = (reply or "") + f"\n（已按你的话更新选型：{'，'.join(changed)}）"

        msg = self.store.add_message(
            pid, "assistant", "text",
            {"text": reply, "accepted": accepted, "overrides": overrides}, plain=reply,
        )
        yield {"type": "message", "message": msg}

        if accepted:
            self.store.update_project(pid, stage="aligned")
            yield self._ev_state(self._project(pid))
            yield {"type": "note", "text": "方案已对齐。下一步我来出落地包：里程碑、任务拆解、接口和代码骨架。",
                   "action": "execute"}
            return

        # 未通过：只重新生成对应部分，不整图重画
        changes = [c for c in (data.get("changes") or []) if isinstance(c, str)]
        yield self._ev_state(self._project(pid))
        yield {"type": "note", "text": "收到修改意见，我按你说的调整方案。"}
        async for ev in self.stage_blueprint(pid, user_text if not changes else
                                             user_text + "\n要改的点：" + "；".join(changes)):
            yield ev

    # ================= 5. 执行 =================

    async def stage_execute(self, pid: str, user_text: str = "") -> AsyncIterator[dict]:
        p = self._project(pid)
        prd = {k: v for k, v in (p.get("prd") or {}).items() if not k.startswith("_")}
        bp = {k: v for k, v in (p.get("blueprint") or {}).items() if not k.startswith("_")}
        stack = p.get("stack") or {}
        history = context.history_block(self.store.list_messages(pid, limit=40))

        yield self._ev_status("正在拆解里程碑与任务…")

        # 关键修复：以前只传 one_liner/mvp_features/agent_design/metrics，
        # 漏了 data_contract、non_goals、workflows，导致接口和实体对不上。
        prd_view = context.prd_for_exec(prd)
        bp_view = context.blueprint_for_exec(bp, stack)

        ctx = context.fit("exec", {
            "产品定位": prd_view.get("one_liner") or "",
            "明确不做（非目标）": prompts.fmt_json(prd_view.get("non_goals") or []),
            "数据契约（接口字段必须与此一致）": prompts.fmt_json(prd_view.get("data_contract") or []),
            "端到端流程（任务要覆盖全部流程）": prompts.fmt_json(prd_view.get("workflows") or []),
            "功能清单": prompts.fmt_json(prd_view.get("mvp_features") or []),
            "成功指标": prompts.fmt_json(prd_view.get("metrics") or []),
            "架构与选型": prompts.fmt_json(bp_view),
            "用户历史要求（含明确排除项）": history or "（无）",
            "本轮补充": user_text or "（无）",
        })

        plan: dict = {}
        try:
            plan = await llm.chat_json(
                prompts.EXEC_PLAN_SYSTEM, ctx + "\n\n请输出里程碑与任务拆解。",
                temperature=0.35, max_tokens=7000,
                purpose="⑤ 落地：任务拆解",
            )
        except LLMError as e:
            yield {"type": "error", "text": f"任务拆解失败：{e}"}

        yield self._ev_status("正在写接口与代码骨架…")

        # 接口阶段把任务列表也带上，保证接口能覆盖任务里提到的能力
        ctx2 = context.fit("exec", {
            "产品定位": prd_view.get("one_liner") or "",
            "数据契约（实体与字段，接口必须完全对应）": prompts.fmt_json(prd_view.get("data_contract") or []),
            "明确不做（非目标，不要生成对应接口）": prompts.fmt_json(prd_view.get("non_goals") or []),
            "端到端流程": prompts.fmt_json(prd_view.get("workflows") or []),
            "功能清单": prompts.fmt_json(prd_view.get("mvp_features") or []),
            "已拆解的任务（接口要能支撑每条任务）": prompts.fmt_json(
                [{"title": t.get("title"), "desc": (t.get("desc") or "")[:80]}
                 for t in (plan.get("tasks") or [])][:14]
            ),
            "技术栈": prompts.fmt_json(stack),
            "用户历史要求": history or "（无）",
            "本轮补充": user_text or "（无）",
        })

        code: dict = {}
        try:
            code = await llm.chat_json(
                prompts.EXEC_CODE_SYSTEM, ctx2 + "\n\n请输出接口契约与代码骨架。",
                temperature=0.3, max_tokens=7000,
                purpose="⑤ 落地：接口与代码骨架",
            )
        except LLMError as e:
            yield {"type": "error", "text": f"代码骨架生成失败：{e}"}

        if not plan and not code:
            yield {"type": "error", "text": "落地包生成失败，请重试。"}
            return

        data = {
            "milestones": plan.get("milestones") or [],
            "tasks": plan.get("tasks") or [],
            "file_tree": plan.get("file_tree") or [],
            "acceptance": plan.get("acceptance") or [],
            "api_spec": code.get("api_spec") or [],
            "code_samples": code.get("code_samples") or [],
            "handoff": code.get("handoff") or plan.get("handoff") or "",
        }
        data = self._sanitize_exec(data)

        # ---- 交付前自检 ----
        # 用确定性规则检查硬伤，不依赖模型判断。
        # 检查结果随落地包一起返回，用户能直接看到哪里对不上。
        yield self._ev_status("正在检查一致性…")
        report = None
        try:
            report = await verify.verify_async(prd, data, self.vectors)
            _tr = trace.get()
            if _tr:
                _tr.write("verify", stage="首次自检", result=report.to_dict())
        except Exception as e:  # noqa: BLE001
            print(f"[engine] 自检失败：{e}")

        if report and not report.ok():
            # 有阻塞项：先尝试带问题重生成一次
            errs = report.errors
            yield {
                "type": "status",
                "text": f"发现 {len(errs)} 处阻塞问题，正在自动修正…",
            }
            fix_ctx = context.fit("exec", {
                "数据契约（实体与字段）": prompts.fmt_json(
                    [c for c in (prd.get("data_contract") or [])]
                ),
                "功能清单": prompts.fmt_json(prd.get("mvp_features") or []),
                "上一版任务": prompts.fmt_json(
                    [{"title": t.get("title"), "desc": (t.get("desc") or "")[:100]}
                     for t in (data.get("tasks") or [])]
                ),
                "上一版接口": prompts.fmt_json(data.get("api_spec") or []),
                "自检发现的问题（必须全部解决）": prompts.fmt_json(
                    [{"位置": i.where, "问题": i.detail, "建议": i.fix_hint}
                     for i in errs]
                ),
            })
            try:
                patched = await llm.chat_json(
                    prompts.EXEC_FIX_SYSTEM,
                    fix_ctx + "\n\n请输出修正后的完整落地包。",
                    temperature=0.3, max_tokens=7000,
                    purpose="⑤ 落地：自检后自动修正",
                )
                if patched and (patched.get("tasks") or patched.get("api_spec")):
                    merged = dict(data)
                    for k in ("milestones", "tasks", "file_tree", "acceptance",
                              "api_spec", "code_samples", "handoff"):
                        if patched.get(k):
                            merged[k] = patched[k]
                    data = self._sanitize_exec(merged)
                    # 重新检查
                    report = await verify.verify_async(prd, data, self.vectors)
                    _tr = trace.get()
                    if _tr:
                        _tr.write("verify", stage="修正后重检", result=report.to_dict())
                    yield {
                        "type": "status",
                        "text": f"修正完成，剩余 {len(report.errors)} 处阻塞",
                    }
            except LLMError as e:
                yield {"type": "error", "text": f"自动修正失败（保留原结果）：{e}"}

        # 把自检结果写进落地包，供前端展示与落盘
        if report:
            data["_verify"] = report.to_dict()

        # ---- 交叉评审 ----
        # 规则查硬伤，评审查软伤（指标冲突、架构不匹配等）。
        # 评审不作为阻塞项，只做提示 —— 模型判断有不确定性。
        yield self._ev_status("正在进行交叉评审…")
        try:
            raw = await review.review(prd, {**data, "_stack": stack})
            summary = review.summarize(raw)
            _tr = trace.get()
            if _tr:
                _tr.write("review", raw=raw, summary=summary)
            if summary.get("ok"):
                data["_review"] = summary
        except Exception as e:  # noqa: BLE001
            print(f"[engine] 交叉评审失败：{e}")

        ver = self.store.add_version(pid, "exec", data, note="落地包")
        self.store.update_project(pid, exec_json=data, stage="done")

        msg = self.store.add_message(
            pid, "assistant", "exec",
            {"exec": data, "version": ver, "verify": data.get("_verify")},
            plain=f"落地包 v{ver}：{data.get('handoff','')}",
        )
        yield {"type": "message", "message": msg}

        # 落盘成可交付文档
        try:
            paths = self._export(pid, p, prd, bp, data)
            yield {"type": "files", "paths": paths}
        except Exception as e:  # noqa: BLE001
            yield {"type": "error", "text": f"导出文件失败（不影响查看）：{e}"}

        yield self._ev_state(self._project(pid))
        yield {"type": "note", "text": "落地包已生成，右侧「交付文件」可直接打开或下载。", "action": ""}

    # ================= 6. 联网调研（随时可用） =================

    async def stage_research(self, pid: str, user_text: str) -> AsyncIterator[dict]:
        p = self._project(pid)
        query = (user_text or "").strip()
        if not query:
            prd = p.get("prd") or {}
            query = f"{prd.get('title') or p['title']} 同类产品 实现方案"
        yield self._ev_status(f"正在联网检索：{query[:40]}…")
        bundle = await deep_search([query], settings.SEARCH_TOP_K, read_pages=3)
        results = bundle.get("results", [])
        if not results:
            yield {"type": "error", "text": "这次没检索到结果，换个说法再试一次。"}
            return

        yield self._ev_status("正在归纳检索结果…")
        brief = ""
        try:
            sys_p = f"""{prompts.PERSONA}

你当前职责：**调研员**。根据检索结果，给用户一份 3-5 句的要点归纳：同行怎么做的、有什么现成方案、有哪些坑。
必须指明信息来自第几条结果（用 [1][2] 标注）。术语要带括号解释。"""
            usr = f"""用户想了解：{query}

检索结果：
{bundle.get('text','')[:4000]}

{proxy_schema_brief()}"""
            data = await llm.chat_json(sys_p, usr, temperature=0.3, max_tokens=1200,
                                       purpose="⑥ 联网调研：归纳检索结果")
            brief = data.get("brief") or ""
        except LLMError:
            brief = f"检索到 {len(results)} 条相关结果，可点开核对。"

        msg = self.store.add_message(
            pid, "assistant", "web",
            {"queries": bundle.get("queries", []), "results": compact_results(results, 8),
             "summary": brief or f"检索到 {len(results)} 条相关结果，可点开核对。"},
            plain=f"联网调研：{query[:60]}",
        )
        yield {"type": "message", "message": msg}
        self.store.append_memory(pid, [f"调研过：{query[:60]}"])
        yield self._ev_state(self._project(pid))

    # ================= 导出 =================

    @staticmethod
    def _sanitize_exec(data: dict) -> dict:
        """规整落地包，去掉空壳条目，避免前端表格错行。"""
        out: dict = {}
        out["milestones"] = [
            {
                "name": str(m.get("name") or "")[:20],
                "week": str(m.get("week") or "")[:20],
                "deliverable": str(m.get("deliverable") or "")[:300],
            }
            for m in (data.get("milestones") or []) if isinstance(m, dict) and m.get("name")
        ][:6]
        # 注意：title 和 depends 必须用同一个截断长度。
        # 之前 title 截 60 而 depends 也截 60，但 depends 引用的原始标题
        # 可能超过 60 字，截断后两边字符串不同，依赖校验就会误报"任务不存在"。
        # 现在统一按 title 的最终值来重写 depends。
        raw_tasks = [t for t in (data.get("tasks") or [])
                     if isinstance(t, dict) and t.get("title")]
        # 先建立 原始标题 → 截断后标题 的映射
        title_map: dict[str, str] = {}
        for t in raw_tasks:
            full = str(t.get("title") or "").strip()
            short = full[:60]
            title_map[full] = short
            # 也登记去掉尾部括号说明的形式，提高匹配率
            base = full.split("（")[0].strip()
            if base:
                title_map.setdefault(base, short)

        def resolve_dep(dep: str) -> str:
            """把依赖名解析成实际存在于任务列表里的标题。"""
            d = (dep or "").strip()
            if not d or d in ("无", "-", "none", "None", "—"):
                return ""
            if d in title_map:
                return title_map[d]
            # 前缀匹配：依赖写的是标题的前半段
            for full, short in title_map.items():
                if full.startswith(d) or d.startswith(full):
                    return short
            for short in title_map.values():
                if short.startswith(d[:20]) or d.startswith(short[:20]):
                    return short
            return ""  # 找不到就清空，避免误报

        out["tasks"] = [
            {
                "title": str(t.get("title") or "")[:60],
                "owner_role": str(t.get("owner_role") or "研发")[:12],
                "estimate": t.get("estimate") if isinstance(t.get("estimate"), (int, float)) else 1,
                "depends": resolve_dep(str(t.get("depends") or "")),
                "desc": str(t.get("desc") or "")[:300],
            }
            for t in raw_tasks
        ][:16]
        out["file_tree"] = [str(x).strip() for x in (data.get("file_tree") or []) if str(x).strip()][:30]
        out["api_spec"] = [
            {
                "method": str(a.get("method") or "GET").upper()[:8],
                "path": str(a.get("path") or "")[:80],
                "req": str(a.get("req") or "")[:200],
                "resp": str(a.get("resp") or "")[:200],
            }
            for a in (data.get("api_spec") or []) if isinstance(a, dict) and a.get("path")
        ][:10]
        out["code_samples"] = [
            {
                "path": str(c.get("path") or f"sample_{i}.txt")[:80],
                "lang": str(c.get("lang") or "")[:20],
                "note": str(c.get("note") or "")[:160],
                "code": str(c.get("code") or ""),
            }
            for i, c in enumerate(data.get("code_samples") or [])
            if isinstance(c, dict) and str(c.get("code") or "").strip()
        ][:3]
        out["acceptance"] = [str(a)[:200] for a in (data.get("acceptance") or []) if a][:12]
        out["handoff"] = str(data.get("handoff") or "")[:300]
        # 自检结果原样保留（不是用户数据，不需要清洗）
        if data.get("_verify"):
            out["_verify"] = data["_verify"]
        if data.get("_review"):
            out["_review"] = data["_review"]
        return out

    def _export(self, pid: str, p: dict, prd: dict, bp: dict, ex: dict) -> list[dict]:
        out_dir = settings.WORKSPACE / pid
        out_dir.mkdir(parents=True, exist_ok=True)

        def w(name: str, content: str) -> dict:
            f = out_dir / name
            f.write_text(content, encoding="utf-8")
            return {"name": name, "path": str(f), "bytes": len(content.encode("utf-8"))}

        files = [
            w("01-PRD.md", render_prd_md(prd)),
            w("02-方案与选型.md", render_blueprint_md(bp, p.get("stack") or {})),
            w("03-落地包.md", render_exec_md(ex)),
        ]
        tree = "\n".join(f"- `{x}`" for x in (ex.get("file_tree") or []))
        files.append(w("04-目录结构.md", f"# {prd.get('title','项目')} 目录结构\n\n{tree}\n"))
        for i, cs in enumerate(ex.get("code_samples") or []):
            if not isinstance(cs, dict) or not cs.get("code"):
                continue
            safe = re.sub(r"[^A-Za-z0-9_.\-/]", "_", str(cs.get("path") or f"sample_{i}.txt"))
            safe = safe.lstrip("/").replace("..", "_")
            files.append(w(f"snippet-{i+1}-{safe.split('/')[-1]}", str(cs["code"])))
        return files

    # ================= 结构化答案回填 =================

    # 槽位类型：列表型 vs 文本型
    LIST_SLOTS = {"core_actions", "non_goals", "success_metrics"}

    def _apply_answers(self, pid: str, answers: list[dict]) -> list[str]:
        """把前端传来的结构化回答直接写进需求槽位。

        入参形如：
            [{"slot": "problem", "values": ["每周10-15场", "自定义补充"]},
             {"slot": "delivery_form", "values": ["网页，上传录音文件"]}]

        为什么要这么做：
        原来只把答案拼成「问题：答案」的文字丢给模型，模型得自己判断
        这句该填到哪个维度。实测它会漏、会放错格子，尤其是用户自己
        手写的内容。带上 slot 后由代码直接落位，零歧义。

        返回：成功写入的槽位名列表（用于回显给用户确认）
        """
        p = self._project(pid)
        prd = p.get("prd") or {}
        slots = dict(prd.get("_slots") or {})
        applied: list[str] = []

        for a in answers:
            if not isinstance(a, dict):
                continue
            slot = str(a.get("slot") or "").strip()
            if slot not in (
                "problem", "users", "status_quo", "core_actions",
                "delivery_form", "success_metrics", "constraints", "non_goals",
            ):
                continue

            raw = a.get("values") or a.get("value") or []
            if isinstance(raw, str):
                vals = [raw.strip()] if raw.strip() else []
            elif isinstance(raw, list):
                vals = [str(v).strip() for v in raw if str(v).strip()]
            else:
                vals = []
            if not vals:
                continue

            if slot in self.LIST_SLOTS:
                # 列表型：去重合并
                cur = slots.get(slot) or []
                if isinstance(cur, str):
                    cur = [cur] if cur.strip() else []
                merged = list(dict.fromkeys([*cur, *vals]))
                slots[slot] = merged
            else:
                # 文本型：新答案覆盖旧值（用户明确选了就以他为准）
                if len(vals) == 1:
                    slots[slot] = vals[0]
                else:
                    slots[slot] = "；".join(vals)
            applied.append(slot)

        if applied:
            prd["_slots"] = slots
            self.store.update_project(pid, prd_json=prd)
        return list(dict.fromkeys(applied))

    # ================= 入口 =================

    async def turn(
        self, pid: str, user_text: str, action: str = "auto",
        answers: list[dict] | None = None,
    ) -> AsyncIterator[dict]:
        p = self._project(pid)
        stage = p["stage"]
        user_text = (user_text or "").strip()

        # 轨迹：开始记录本次调用（PM_TRACE=1 时才真正写盘）
        tr = trace.start(pid)
        tr.write(
            "turn_start",
            stage=stage,
            action=action,
            user_text=user_text,
            answers=answers or [],
            idea=p.get("idea"),
            title=p.get("title"),
            slots_before=(p.get("prd") or {}).get("_slots") or {},
            memory=p.get("memory") or [],
        )

        # ---- 结构化答案：直接写回槽位 ----
        # 用户在追问卡上点选/自己填的内容带 slot 传上来，
        # 这里按 slot 直接并进需求槽位，不再依赖模型二次归类。
        # 这样「自己填」的内容一定进对应格子，不会跑到别的维度去。
        applied: list[str] = []
        if answers:
            applied = self._apply_answers(pid, answers)
            if applied:
                # 回显给用户，让他确认这些答案落到哪个格子里了
                yield {
                    "type": "status",
                    "text": f"已记录 {len(applied)} 项回答：" + "、".join(applied),
                }

        # 用户消息只记一条：有结构化答案时，把落位信息并进同一句
        if user_text:
            plain = user_text
            if applied:
                plain = f"{user_text}\n（已写入槽位：{'、'.join(applied)}）"
            self.store.add_message(pid, "user", "text", {"text": plain}, plain=plain)

        # auto：按阶段路由（事件流旁路记录，供轨迹审查）
        async def _wrap(gen):
            async for ev in gen:
                tr.write("event", payload=ev)
                yield ev

        try:
            # 显式指定 action 的路径也要包在 try 里，
            # 否则它们的 turn_end 记不上。
            # 实测 7 轮对话只有 4 条 turn_end：gen_prd / gen_blueprint / execute
            # 这三条都在 try 之前 return，跳过了 finally 里的记录。
            if action == "gen_prd":
                async for ev in _wrap(self.stage_prd(pid, user_text)):
                    yield ev
                return
            if action == "gen_blueprint":
                async for ev in _wrap(self.stage_blueprint(pid, user_text)):
                    yield ev
                return
            if action == "execute":
                async for ev in _wrap(self.stage_execute(pid, user_text)):
                    yield ev
                return

            if action == "research":
                async for ev in _wrap(self.stage_research(pid, user_text)):
                    yield ev
                return

            if stage == "discovery":
                async for ev in _wrap(self.stage_discovery(pid, user_text, answers)):
                    yield ev
            elif stage == "prd":
                if user_text:
                    async for ev in _wrap(self.stage_prd(pid, user_text)):
                        yield ev
                else:
                    async for ev in _wrap(self.stage_blueprint(pid, "")):
                        yield ev
            elif stage == "blueprint":
                if user_text:
                    async for ev in _wrap(self.stage_align(pid, user_text)):
                        yield ev
                else:
                    async for ev in _wrap(self.stage_blueprint(pid, "")):
                        yield ev
            elif stage == "aligned":
                async for ev in _wrap(self.stage_execute(pid, user_text)):
                    yield ev
            else:  # done
                async for ev in _wrap(self.stage_execute(pid, user_text or "根据我的新要求更新落地包")):
                    yield ev
        finally:
            # 放在 finally：即使客户端提前断开也能记录到这一轮的最终状态
            try:
                final = self._project(pid)
                tr.write(
                    "turn_end",
                    stage=final["stage"],
                    completeness=final.get("completeness"),
                    slots_after=(final.get("prd") or {}).get("_slots") or {},
                )
            except Exception:  # noqa: BLE001
                pass


def proxy_schema() -> str:
    return """
schema：
{"accepted": true,
 "stack_overrides": {"前端": "用户点名的技术名"},
 "reply": "给用户的回应（若未通过，说清要改哪几处）",
 "changes": ["要改的点"]}"""


def proxy_schema_brief() -> str:
    return """
schema：
{"brief": "3-5 句要点归纳，用 [1][2] 标注来源序号", "key_findings": ["要点1", "要点2"]}"""


# --------------------------------------------------------------------------
# Markdown 渲染
# --------------------------------------------------------------------------

def render_prd_md(prd: dict) -> str:
    if not prd:
        return "# PRD\n\n（空）\n"
    L: list[str] = []
    L.append(f"# {prd.get('title','PRD')}")
    L.append(f"\n> {prd.get('one_liner','')}\n")
    if prd.get("background"):
        L.append(f"## 1. 背景\n\n{prd['background']}\n")
    if prd.get("problem_statement"):
        L.append(f"## 2. 问题陈述\n\n{prd['problem_statement']}\n")
    if prd.get("target_users"):
        L.append("## 3. 目标用户\n\n| 角色 | 痛点 | 场景 |\n| --- | --- | --- |")
        for u in prd["target_users"]:
            L.append(f"| {u.get('name','')} | {u.get('pain','')} | {u.get('scenario','')} |")
        L.append("")
    if prd.get("goals"):
        L.append("## 4. 目标\n\n" + "\n".join(f"- {g}" for g in prd["goals"]) + "\n")
    if prd.get("non_goals"):
        L.append("## 5. 非目标（本期不做）\n\n" + "\n".join(f"- {g}" for g in prd["non_goals"]) + "\n")
    if prd.get("mvp_features"):
        L.append("## 6. MVP 功能\n\n| 优先级 | 功能 | 说明（输入→处理→输出） |\n| --- | --- | --- |")
        for f in prd["mvp_features"]:
            L.append(f"| {f.get('priority','')} | {f.get('name','')} | {f.get('desc','')} |")
        L.append("")
    if prd.get("workflows"):
        L.append("## 7. 关键流程\n")
        for w in prd["workflows"]:
            L.append(f"### {w.get('name','')}\n")
            for i, s in enumerate(w.get("steps") or [], 1):
                L.append(f"{i}. {s}")
            L.append("")
    ad = prd.get("agent_design") or {}
    if ad:
        L.append("## 8. Agent 设计\n")
        for label, key in [("输入理解", "input_parsing"), ("记忆", "memory"),
                           ("失败兜底", "fallback"), ("人工介入", "human_in_the_loop")]:
            if ad.get(key):
                L.append(f"**{label}**：{ad[key]}\n")
        if ad.get("tools"):
            L.append("**工具**：\n" + "\n".join(f"- {t}" for t in ad["tools"]) + "\n")
    if prd.get("data_contract"):
        L.append("## 9. 数据契约\n\n| 实体 | 字段 | 说明 |\n| --- | --- | --- |")
        for d in prd["data_contract"]:
            L.append(f"| {d.get('entity','')} | {d.get('fields','')} | {d.get('note','')} |")
        L.append("")
    if prd.get("metrics"):
        L.append("## 10. 成功指标\n\n| 指标 | 目标 | 怎么测 |\n| --- | --- | --- |")
        for m in prd["metrics"]:
            L.append(f"| {m.get('name','')} | {m.get('target','')} | {m.get('how','')} |")
        L.append("")
    if prd.get("risks"):
        L.append("## 11. 风险\n\n" + "\n".join(f"- {r}" for r in prd["risks"]) + "\n")
    if prd.get("open_questions"):
        L.append("## 12. 待拍板\n\n" + "\n".join(f"- {r}" for r in prd["open_questions"]) + "\n")
    return "\n".join(L)


def render_blueprint_md(bp: dict, stack: dict) -> str:
    if not bp:
        return "# 方案\n\n（空）\n"
    L = [f"# 方案与选型\n", f"> {bp.get('summary','')}\n"]
    if bp.get("architecture_style"):
        L.append(f"**架构**：{bp['architecture_style']}\n")
    if bp.get("nodes"):
        L.append("## 工作流\n\n| 层 | 节点 | 类型 | 说明 |\n| --- | --- | --- | --- |")
        for n in bp["nodes"]:
            L.append(f"| {n.get('lane','')} | {n.get('label','')} | {n.get('type','')} | {n.get('desc','')} |")
        L.append("")
    if bp.get("edges"):
        L.append("## 数据流\n\n" + "\n".join(
            f"- {e.get('from','')} → {e.get('to','')}：{e.get('label','')}" for e in bp["edges"]) + "\n")
    if bp.get("tech_options"):
        L.append("## 技术选型\n")
        for layer in bp["tech_options"]:
            L.append(f"### {layer.get('layer','')}（已选：{stack.get(layer.get('layer','')) or layer.get('recommended','')}）\n")
            for o in layer.get("options") or []:
                mark = "✅" if o.get("name") == layer.get("recommended") else "▫️"
                L.append(f"- {mark} **{o.get('name','')}**（贴合度 {o.get('fit','-')}）：{o.get('why','')}；代价：{o.get('tradeoff','')}")
            L.append("")
    if bp.get("phases"):
        L.append("## 分期\n\n| 阶段 | 工期(天) | 交付 |\n| --- | --- | --- |")
        for ph in bp["phases"]:
            L.append(f"| {ph.get('name','')} | {ph.get('days','')} | {ph.get('output','')} |")
        L.append("")
    if bp.get("risks"):
        L.append("## 技术风险\n\n" + "\n".join(f"- {r}" for r in bp["risks"]) + "\n")
    if bp.get("effort"):
        L.append(f"## 投入\n\n{bp['effort']}\n")
    web = bp.get("_web") or []
    if web:
        L.append("## 参考来源\n\n" + "\n".join(f"- [{w.get('title','')}]({w.get('url','')})" for w in web) + "\n")
    return "\n".join(L)


def render_exec_md(ex: dict) -> str:
    if not ex:
        return "# 落地包\n\n（空）\n"
    L = ["# 落地包\n"]
    if ex.get("handoff"):
        L.append(f"> {ex['handoff']}\n")
    if ex.get("milestones"):
        L.append("## 里程碑\n\n| 里程碑 | 时间 | 可验收产出 |\n| --- | --- | --- |")
        for m in ex["milestones"]:
            L.append(f"| {m.get('name','')} | {m.get('week','')} | {m.get('deliverable','')} |")
        L.append("")
    if ex.get("tasks"):
        L.append("## 任务拆解\n\n| 任务 | 角色 | 人天 | 依赖 |\n| --- | --- | --- | --- |")
        for t in ex["tasks"]:
            L.append(f"| {t.get('title','')} | {t.get('owner_role','')} | {t.get('estimate','')} | {t.get('depends','') or '-'} |")
        L.append("")
    if ex.get("api_spec"):
        L.append("## 接口\n\n| 方法 | 路径 | 请求 | 响应 |\n| --- | --- | --- | --- |")
        for a in ex["api_spec"]:
            L.append(f"| {a.get('method','')} | `{a.get('path','')}` | {a.get('req','')} | {a.get('resp','')} |")
        L.append("")
    if ex.get("file_tree"):
        L.append("## 目录结构\n\n```\n" + "\n".join(ex["file_tree"]) + "\n```\n")
    for i, cs in enumerate(ex.get("code_samples") or []):
        if isinstance(cs, dict) and cs.get("code"):
            L.append(f"## 代码骨架 {i+1}：`{cs.get('path','')}`\n\n{cs.get('note','')}\n")
            L.append(f"```{cs.get('lang','')}\n{cs['code']}\n```\n")
    if ex.get("acceptance"):
        L.append("## 验收标准\n\n" + "\n".join(f"- [ ] {a}" for a in ex["acceptance"]) + "\n")
    return "\n".join(L)
