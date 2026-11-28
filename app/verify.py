"""交付前自检：用代码规则找出硬伤，不依赖模型判断。

设计原则：
1. **只查能客观判断的**，不评价"好不好"
2. **每条问题必须指向具体位置**，能让人立刻去改
3. **分级**：error 阻止交付，warn 提示用户确认

为什么用规则而非模型：
模型评审有幻觉风险，且同样的输入可能给出不同结论。
规则检查是确定性的 —— 同样输入必然同样输出，可以进 CI。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Issue:
    level: str          # error | warn | info
    code: str           # 唯一标识，便于统计和文档引用
    where: str          # 具体位置
    detail: str         # 问题描述
    fix_hint: str = ""  # 怎么改


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    def add(self, level: str, code: str, where: str, detail: str, fix_hint: str = "") -> None:
        self.issues.append(Issue(level, code, where, detail, fix_hint))

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warns(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warn"]

    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok(),
            "errors": len(self.errors),
            "warns": len(self.warns),
            "issues": [
                {"level": i.level, "code": i.code, "where": i.where,
                 "detail": i.detail, "fix_hint": i.fix_hint}
                for i in self.issues
            ],
        }


# 语义匹配结果缓存：feature 名 → (是否覆盖, 相似度, 匹配到的接口)
# 由 verify_async 填入，check_consistency 读它。这样同步规则检查
# 也能用上向量判断，而不用把整个 verify 改成 async。
_sem_cache: dict[str, tuple[bool, float, str]] = {}


# ---------------------------------------------------------------------------
# 检查项
# ---------------------------------------------------------------------------

def check_metric_consistency(prd: dict, report: Report) -> None:
    """检查指标之间是否存在数学矛盾。

    实测发现的真实问题（来自交叉评审）：
    「若 90% 为逐题一致率，则一份 10 题作业全部一致的概率约 0.9^10≈35%，
      直接通过率上限远低于 70%；两个指标在题级/份级口径上数学不自洽」

    这类问题纯靠规则就能抓，不需要模型判断：
    - 逐题准确率 90%  + 要求整份通过率 70% → 数学上不可能（0.9^N 会衰减）
    - 单题耗时 60 秒  + 要求整份 20 秒    → 时间上不可能
    - 覆盖率 95%     + 要求零漏报        → 定义上冲突

    检查逻辑：
    1. 抽取所有指标里的数字和百分比，识别「题级/份级」「单次/批量」口径
    2. 对可能冲突的组合做算术验证
    3. 只在明确算不通时报警，模棱两可的交给人看
    """
    metrics = prd.get("metrics") or []
    if len(metrics) < 2:
        return

    def text_of(m: dict) -> str:
        return f"{m.get('name','')} {m.get('target','')} {m.get('how','')}"

    def pct(s: str) -> float | None:
        """从文字里抽百分比，返回 0-100 的数值。"""
        import re as _re

        m = _re.search(r"(\d+(?:\.\d+)?)\s*%", s)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
        return None

    def secs(s: str) -> float | None:
        """从文字里抽秒数。"""
        import re as _re

        m = _re.search(r"(\d+(?:\.\d+)?)\s*(秒|s\b|sec)", s)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
        m = _re.search(r"(\d+(?:\.\d+)?)\s*(分钟|min)", s)
        if m:
            try:
                return float(m.group(1)) * 60
            except ValueError:
                return None
        return None

    # ---- 1. 逐题准确率 vs 整份通过率 ----
    # 关键：只认「准确率/一致率/正确率」这类质量指标，
    # 不能把「使用率/留存率/覆盖率」也算进来 —— 它们不是同一个维度。
    #
    # 踩过的坑：原来只看百分比 + 关键词，把
    # 「讲评清单使用率 ≥80%」当成了逐题准确率，
    # 算出「10 题全对上限 10.7%」，误报。
    QUALITY_KEYS = ("准确率", "一致率", "正确率", "命中率", "召回率", "精确率",
                    "达标率", "通过率", "合格率", "合规率", "识别率", "判对率")
    # 这些词出现说明是运营/使用维度，不参与数学验证
    USAGE_KEYS = ("使用率", "留存", "活跃", "覆盖率", "采用率", "满意度",
                  "观看率", "打开率", "完成率")

    item_level = []   # (name, pct)
    whole_level = []  # (name, pct)
    for m in metrics:
        t = text_of(m)
        p = pct(t)
        if p is None:
            continue
        name = m.get("name", "")
        # 运营类指标直接跳过
        if any(k in t for k in USAGE_KEYS):
            continue
        # 必须是质量类指标
        if not any(k in t for k in QUALITY_KEYS):
            continue
        if any(k in t for k in ("逐题", "每道题", "单题", "各题", "按题")):
            item_level.append((name, p))
        elif any(k in t for k in ("整份", "每份", "一份", "全篇", "整体通过")):
            whole_level.append((name, p))

    # 兜底：名目是「准确率」按逐题算，名目是「通过率」按整份算
    if not item_level:
        for m in metrics:
            t = text_of(m)
            p = pct(t)
            if p and any(k in t for k in QUALITY_KEYS) \
                    and not any(k in t for k in USAGE_KEYS):
                item_level.append((m.get("name", ""), p))
    if not whole_level:
        for m in metrics:
            t = text_of(m)
            p = pct(t)
            if p and "通过率" in t and not any(k in t for k in USAGE_KEYS):
                whole_level.append((m.get("name", ""), p))

    # 再兜底一层：像「术语一致性达标率 100%」这类，
    # 既没有「整份」也没有「通过率」字样，但要求 100% 就是整份口径。
    # 实测漏报：「翻译准确率 98%」vs「术语一致性达标率 100%」没被算出来。
    if not whole_level:
        for m in metrics:
            t = text_of(m)
            p = pct(t)
            if p and p >= 100 and any(k in t for k in QUALITY_KEYS) \
                    and not any(k in t for k in USAGE_KEYS):
                whole_level.append((m.get("name", ""), p))

    # ---- 剔除「确定性规则」类指标 ----
    # 有些 100% 指标不是概率问题，是确定性检查：
    #   「同一术语在同篇内只出现一种译法 100%」← 查一遍译法是否相同即可
    #   「格式合格率：标题层级结构与原文一致 99%」← 结构比对
    # 这类指标的实现是「检查→不通过就驳回」，不存在 0.98^n 衰减，
    # 拿它去算通过率上限是误报。实测「术语校对翻译台」因此被误报。
    DETERMINISTIC_HINT = ("只出现一种", "只出现", "同篇内", "保持一致", "统一为",
                          "不允许", "必须一致", "结构一致", "按规则", "确定性",
                          "不允许出现", "只能出现")

    def is_deterministic(name: str) -> bool:
        for m in metrics:
            if m.get("name") == name:
                t = text_of(m)
                return any(k in t for k in DETERMINISTIC_HINT)
        return False

    whole_level = [(n, p) for n, p in whole_level if not is_deterministic(n)]

    # 估算题量：从指标或功能描述里找「N 题」
    import re as _re

    n_items = 10  # 默认按 10 题估
    for src in (metrics, prd.get("mvp_features") or []):
        for m in src:
            txt = f"{m.get('name','')} {m.get('target','')} {m.get('desc','')}"
            mm = _re.search(r"(\d+)\s*题", txt)
            if mm:
                try:
                    n_items = int(mm.group(1))
                    break
                except ValueError:
                    pass
        else:
            continue
        break
    if not 1 <= n_items <= 100:
        n_items = 10

    # 只取最严格的那一组比对（准确率最低的 vs 通过率最高的），
    # 避免多个同类指标互相干扰。
    # 比如同时有「客观题准确率 98%」和「解答题一致率 90%」，
    # 应该用 90%（更严格）去算整份通过率上限。
    if item_level and whole_level:
        worst_item = min(item_level, key=lambda x: x[1])
        best_whole = max(whole_level, key=lambda x: x[1])
        # 同名指标不和自己比（实测「生成准确率」既被当成逐题又被当成整份）
        if worst_item[0] != best_whole[0]:
            cap = (worst_item[1] / 100.0) ** n_items * 100
            if best_whole[1] > cap + 5:  # 留 5 个点容差
                report.add(
                    "error", "PRD-007",
                    f"指标「{worst_item[0]}」与「{best_whole[0]}」",
                    f"逐题 {worst_item[1]:.0f}% 的前提下，一份 {n_items} 题全部达标的"
                    f"理论上限约 {cap:.1f}%，但要求整份通过率 {best_whole[1]:.0f}%，"
                    f"数学上做不到",
                    f"要么把整份通过率降到 {cap:.0f}% 以下，"
                    f"要么明确「通过」不是指全部题目都对（比如允许 1-2 题错）",
                )

    # ---- 2. 单次耗时 vs 整份/批量耗时 ----
    single = []   # (name, secs)
    total = []    # (name, secs)
    for m in metrics:
        t = text_of(m)
        s = secs(t)
        if s is None:
            continue
        if any(k in t for k in ("单题", "每道题", "一道题", "单项")):
            single.append((m.get("name", ""), s))
        elif any(k in t for k in ("整份", "每份", "一份", "全流程", "端到端")):
            total.append((m.get("name", ""), s))

    for sname, ss in single:
        for tname, ts in total:
            if ts < ss:
                report.add(
                    "error", "PRD-008",
                    f"指标「{sname}」与「{tname}」",
                    f"单题要 {ss:.0f} 秒，但整份只给 {ts:.0f} 秒，"
                    f"一份至少 {n_items} 题，时间上不可能",
                    "核对是不是把「人工有效工时」和「全流程墙钟时间」混在一起了",
                )

    # ---- 3. 日均处理量 × 单件耗时 vs 一个班次的工时 ----
    #
    # 实测漏报过的真实问题（处方审核项目）：
    #   单张处方初审时间：160 秒 → 45 秒
    #   审方药师日均处理量：260 张 → 500 张
    #   → 260 × 160 秒 = 11.6 小时，一个 8 小时班次装不下
    #   → 500 × 45 秒 = 6.25 小时，这个反而可行
    # 也就是说「基线」和「目标」两个口径矛盾：
    # 既然现状 260 张就要 11.6 小时，药师不可能一天都在看处方；
    # 而目标侧 500 张只用 6.25 小时，工作量反而比基线翻倍却更省时。
    #
    # 这种「数量 × 单件耗时 = 总工时」的矛盾，只要两个指标同时存在于 PRD
    # 里就能算出来，不需要理解业务。
    import re as _re
    import re as _re2

    def count_of(text: str) -> float | None:
        """抽「N 张/条/单/份」这类处理量。"""
        m = _re.search(r"(\d+(?:\.\d+)?)\s*(张|条|单|份|个|件)", text)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
        return None

    def unit_secs(text: str) -> float | None:
        """抽单件耗时（秒）。只认「每张/单张/每条」这类逐件口径。

        关键：指标常写成「从 30 分钟降到 5 分钟以内」，
        必须取「降到」之后的目标值 —— 那是工具上线后的耗时。
        拿基线的 30 分钟去算会得出「20 份 × 30 分钟 = 10 小时」，
        看着像矛盾，其实是把人工现状当成了工具目标。
        实测踩坑：「日处理量 20 份 × 单份 30 分钟」误报。
        """
        if not any(k in text for k in ("每张", "单张", "每次", "每条",
                                       "单份", "每份", "单个", "单条")):
            return None
        # 优先找「降到 X」「提升到 X」之后的部分，取目标值
        m = _re2.search(r"(?:降到|降低到|压缩到|缩短到|提升到|达到|做到|控制在)\s*"
                        r"(\d+(?:\.\d+)?)\s*(秒|分钟|min|s\b)", text)
        if m:
            try:
                v = float(m.group(1))
                return v * 60 if m.group(2) in ("分钟", "min") else v
            except ValueError:
                pass
        return secs(text)

    def baseline_pair(text: str) -> tuple[float, float] | None:
        """抽「从 A 降到/提升到 B」两侧的数字，用于验证基线是否自洽。

        实测漏报过的矛盾（处方审核项目）：
            单张处方初审时间：从 160 秒降到 45 秒以内
            审方药师日均处理量：从 260 张提升到 500 张
        只校验「目标侧」是 500×45=6.25 小时，看着没问题；
        但**基线侧** 260×160 = 11.6 小时，一个 8 小时班次装不下 ——
        说明这两个指标的基线不是同一口径（或者日量不是纯个人产能）。
        这种基线矛盾同样需要报出来。
        """
        m = _re2.search(
            r"从\s*(\d+(?:\.\d+)?)\s*(秒|分钟|min)?\s*"
            r"(?:降到|降低到|压缩到|缩短到|提升到|升到|达到)\s*"
            r"(\d+(?:\.\d+)?)\s*(秒|分钟|min)", text)
        if not m:
            return None
        def to_s(v: str, u: str | None) -> float:
            f = float(v)
            return f * 60 if u in ("分钟", "min") else f
        return to_s(m.group(1), m.group(2)), to_s(m.group(3), m.group(4))

    def baseline_volume(text: str) -> float | None:
        """抽「从 N 张/份 提升到 M」里的基线量。"""
        m = _re2.search(
            r"从\s*(\d+(?:\.\d+)?)\s*(张|条|单|份|个|件)", text)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
        return None

    volume = []   # (name, count, is_daily)
    per_unit = [] # (name, secs)
    for m in metrics:
        t = text_of(m)
        c = count_of(t)
        if c and any(k in t for k in ("日均", "每天", "每日", "班", "处理量", "产能", "看单量")):
            # 区分日量和月量 —— 月处理量拿来除 8 小时会算出荒谬结果。
            # 实测踩坑：「月处理量 100 份」被当日量，算出 50 小时。
            is_daily = not any(k in t for k in ("月", "周", "季度", "年"))
            volume.append((m.get("name", ""), c, is_daily))
        us = unit_secs(t)
        if us:
            per_unit.append((m.get("name", ""), us))

    # 一个班次按 8 小时算（医疗/审核类岗位的常见排班）
    SHIFT_HOURS = 8

    for vname, vc, is_daily in volume:
        if not is_daily:
            continue  # 非日量不参与班次验证
        for uname, us in per_unit:
            hours = vc * us / 3600
            if hours > SHIFT_HOURS:
                report.add(
                    "error", "PRD-010",
                    f"指标「{vname}」与「{uname}」",
                    f"{vc:.0f} 件 × {us:.0f} 秒 = {hours:.1f} 小时，"
                    f"超过一个 {SHIFT_HOURS} 小时班次，物理上做不完",
                    f"核对基线数字：是不是把「日均量」和「峰值量」混了，"
                    f"或者单件耗时算的是纯操作时间（不含等待/沟通）",
                )
            # 反过来也要查：占用率过低说明两个指标不是同一口径。
            # 阈值定 3% 而不是 15% —— 实测「300 单 × 10 秒 = 0.8 小时」
            # 这类是正常的（AI 自动分诊，人只看异常单），
            # 不该当成问题。只有低到明显不合理时才提醒。
            elif hours < SHIFT_HOURS * 0.03 and vc >= 100:
                report.add(
                    "warn", "PRD-011",
                    f"指标「{vname}」与「{uname}」",
                    f"{vc:.0f} 件 × {us:.0f} 秒 = 只有 {hours:.1f} 小时，"
                    f"占用率不到班次的 3%，两者可能不是同一口径",
                    "确认单件耗时是否只算了机器处理时间（不含人工复核和等待）",
                )

    # ---- 4. 基线侧的自洽性 ----
    # 目标侧算通了不代表基线侧合理。实测处方项目就是这样：
    #   目标侧 500 张 × 45 秒 = 6.25 小时 ✓ 看着没问题
    #   基线侧 260 张 × 160 秒 = 11.6 小时 ✗ 一个班次装不下
    # 说明「日均处理量 260」和「单张 160 秒」不是同一口径
    # （要么 260 是团队总量，要么 160 秒只算纯操作时间）。
    vol_base = []   # (name, count)
    sec_base = []   # (name, baseline_secs)
    for m in metrics:
        t = text_of(m)
        bv = baseline_volume(t)
        if bv and any(k in t for k in ("日均", "每天", "每日", "处理量", "看单量")):
            # 只在指标名/目标里排除「月/周/年」这类周期，
            # 不要看 how 字段 —— 实测踩坑：how 里写「取上线后第 3 个月的月均值」
            # （这是取数口径说明，不是周期），结果整条被误排除。
            head = f"{m.get('name','')} {m.get('target','')}"
            if not any(k in head for k in ("每月", "月均", "每周", "周均", "季度", "年均")):
                vol_base.append((m.get("name", ""), bv))
        bp = baseline_pair(t)
        if bp and any(k in t for k in ("每张", "单张", "单份", "每份", "单条", "单个")):
            sec_base.append((m.get("name", ""), bp[0]))  # 取「从 A」的 A

    for vname, vc in vol_base:
        for sname, ss in sec_base:
            hours = vc * ss / 3600
            if hours > SHIFT_HOURS:
                report.add(
                    "warn", "PRD-012",
                    f"基线「{vname}」{vc:.0f} 件 与「{sname}」{ss:.0f} 秒",
                    f"按现状算 {vc:.0f} × {ss:.0f} 秒 = {hours:.1f} 小时，"
                    f"一个 {SHIFT_HOURS} 小时班次装不下，两个基线数字口径不一致",
                    f"确认 {vc:.0f} 是单人日量还是团队总量，"
                    f"{ss:.0f} 秒是纯操作时间还是含等待",
                )


def check_feature_vs_nongoal(prd: dict, report: Report) -> None:
    """检查 P0 功能是否落进了「明确不做」的范围。

    实测发现的真实问题（来自交叉评审）：
    「『按步骤给分』的前提就是识别多步手写推理链，与非目标明确排除的能力
      直接重叠；解答题与证明题的边界未界定，P0 范围事实上落进了被排除区间」

    但这个检查很容易误报，实测踩过：
    非目标写「不做作文、简答、论述这类主观题的自动评分，本期只做有明确标准的」，
    去掉否定词后切出「填空题」「选择题」，
    结果 P0 功能「自动判对错」因为描述里提到填空题就报冲突 —— 误报。
    实际上那正说明两者是一致的（只做客观题）。

    修法：只在「P0 功能名本身」和「非目标核心概念」高度重合时才报，
    而且要求关键词长度 >= 4 且不落在「举例」语境里。
    """
    feats = [f for f in (prd.get("mvp_features") or []) if f.get("priority") == "P0"]
    non_goals = prd.get("non_goals") or []
    if not feats or not non_goals:
        return

    import re as _re

    NEG = ("不做", "不支持", "不涉及", "不提供", "不用", "排除", "禁止",
           "不实现", "暂不", "不包含", "不处理", "不碰")
    # 这些词出现说明后面是「要做什么」的正面描述，不属于被排除的对象。
    # 实测踩坑：非目标写「本期不做 PDF 还原排版，只交付 Markdown 文件」，
    # 只想到「只做/仅做」，漏了「只交付」，结果 Markdown 被当成排除对象，
    # 所有涉及 Markdown 的 P0 功能全被误报。
    POSITIVE_HINT = ("只做", "仅做", "本期做", "只支持", "只交付", "只输出",
                     "只提供", "只服务", "只保留", "只处理", "聚焦", "限定")

    def core_of(ng: str) -> list[str]:
        s = str(ng)
        # 非目标常写成「不做 X，只做 Y」的形式。
        # 必须把「只做」之后的正面描述整段砍掉，否则会把 Y 里的词
        # 当成被排除的对象 —— 实测踩坑：非目标尾句「只交付 Markdown」，
        # 把 Markdown 切出来当关键词，结果所有涉及 Markdown 的 P0 功能全被误报。
        for ph in POSITIVE_HINT:
            idx = s.find(ph)
            if idx > 0:
                s = s[:idx]
                break
        for n in NEG:
            s = s.replace(n, " ")
        parts = [p.strip() for p in _re.split(r"[，,。；;、/\s]+", s) if p.strip()]
        # 门槛提到 4 字：3 字片段太容易撞（如「文档」「输出」）
        return [p for p in parts if len(p) >= 4]

    for f in feats:
        fname = (f.get("name") or "").strip()
        fdesc = (f.get("desc") or "").strip()
        if not fname:
            continue
        for ng in non_goals:
            kws = core_of(ng)
            # 只用功能名比对，不用描述 —— 描述里提到反面例子是正常的
            hits = [k for k in kws if k in fname]
            if hits:
                report.add(
                    "warn", "PRD-009",
                    f"P0 功能「{fname}」",
                    f"功能名里出现了非目标「{str(ng)[:30]}」的核心词"
                    f"（{'、'.join(hits[:2])}），可能范围冲突",
                    "确认这个功能是不是真的落在「明确不做」的范围里；"
                    "如果是，要么降级为 P1/P2，要么把它从非目标里移除",
                )
                break


def check_prd(prd: dict, report: Report) -> None:
    """PRD 自身的完整性。"""
    feats = prd.get("mvp_features") or []
    contract = prd.get("data_contract") or []
    metrics = prd.get("metrics") or []
    non_goals = prd.get("non_goals") or []

    if not feats:
        report.add("error", "PRD-001", "mvp_features", "没有任何功能定义")

    # 每个功能必须有优先级
    no_prio = [f.get("name", "?") for f in feats if not f.get("priority")]
    if no_prio:
        report.add("error", "PRD-002", "mvp_features",
                   f"{len(no_prio)} 个功能缺优先级：{', '.join(no_prio[:3])}",
                   "补 P0/P1/P2")

    # 每个指标必须有测法
    no_how = [m.get("name", "?") for m in metrics if not m.get("how")]
    if no_how:
        report.add("warn", "PRD-003", "metrics",
                   f"{len(no_how)} 个指标没有测量方法：{', '.join(no_how[:3])}",
                   "补 how 字段，否则无法验收")

    # 指标里的数字无法追溯到用户输入 → 标记为待确认
    if metrics:
        report.add("info", "PRD-004", "metrics",
                   f"共 {len(metrics)} 个指标，其中数值型目标需确认是否来自用户输入",
                   "指标中的数字若为模型推测，应与用户核对该基线")

    if not contract:
        report.add("error", "PRD-005", "data_contract",
                   "没有数据契约，落地阶段无法生成对应接口")
    if not non_goals:
        report.add("warn", "PRD-006", "non_goals",
                   "没有明确非目标，容易范围蔓延")


def check_consistency(prd: dict, ex: dict, report: Report) -> None:
    """PRD 与落地包之间的一致性 —— 这是最关键的检查。

    匹配策略分两级：
    1. 优先用语义匹配结果（_sem_cache，由 verify_async 预先算好）
    2. 语义不可用时退回字符串匹配

    为什么需要语义：功能名「术语表管理」和接口「POST /api/glossaries」
    字符串对不上，但语义上是同一个东西。纯字符串匹配会全部误报。
    """
    feats = prd.get("mvp_features") or []
    contract = prd.get("data_contract") or []
    apis = ex.get("api_spec") or []
    tasks = ex.get("tasks") or []
    acceptance = ex.get("acceptance") or []

    api_text = " ".join(
        f"{a.get('path','')} {a.get('req','')} {a.get('resp','')}" for a in apis
    ).lower()
    task_text = " ".join(
        f"{t.get('title','')} {t.get('desc','')}" for t in tasks
    ).lower()

    # ---- 1. 每个 P0 功能是否被覆盖 ----
    for f in feats:
        if f.get("priority") != "P0":
            continue
        name = (f.get("name") or "").strip()
        if len(name) < 2:
            continue

        # 语义结果优先
        sem = _sem_cache.get(name)

        # 字符串匹配作为兜底
        cands = {name}
        main = re.sub(r"[（(].*?[)）]", "", name).strip()
        if len(main) >= 2:
            cands.add(main)
        for part in re.split(r"[的与和、及（）()\s]+", main):
            if len(part) >= 2:
                cands.add(part)
        str_task = any(c in task_text for c in cands)
        str_api = any(c in api_text for c in cands)

        if sem is not None:
            covered, score, matched = sem
            if not covered:
                report.add("error", "CON-001", f"功能「{name}」(P0)",
                           f"任务与接口里都找不到语义对应的内容（最高相似度 {score:.2f}）",
                           f"补一条覆盖该功能的任务与接口。可参考：{matched or '无'}")
            else:
                # 语义上覆盖了，但要看是任务覆盖还是接口覆盖
                if not str_api and score < 0.68:
                    report.add("info", "CON-002", f"功能「{name}」(P0)",
                               f"语义最接近的是「{matched[:40]}」（相似度 {score:.2f}），"
                               f"略低，确认是否真覆盖")
        else:
            # 语义不可用，用字符串
            if not str_task:
                report.add("error", "CON-001", f"功能「{name}」(P0)",
                           "任务拆解里没有覆盖这个功能", "补一条对应任务")
            if not str_api:
                report.add("warn", "CON-002", f"功能「{name}」(P0)",
                           "接口描述里找不到对应内容", "确认是否需要专门接口")

    # ---- 2. 接口数量是否够 ----
    # 只有语义不可用时才按数量粗略判断。
    # 语义可用时，覆盖情况已经由 CON-001/CON-004 逐项判定，
    # 再按数量算会重复报警（一个接口可覆盖多个功能）。
    p0_count = sum(1 for f in feats if f.get("priority") == "P0")
    if p0_count and len(apis) < p0_count and not _sem_cache:
        report.add("warn", "CON-003", "api_spec",
                   f"{p0_count} 个 P0 功能但只有 {len(apis)} 个接口，可能覆盖不全")

    # ---- 3. 数据契约的实体名是否出现在接口里 ----
    # 判断策略（实测踩坑后调整）：
    #
    # 原来只看语义相似度，结果 CON-004 在 6 个项目里报了 14 次，
    # 全是误报：数据实体「工单」明明有 /api/tickets 等 4 个接口对应，
    # 但相似度只有 0.47 —— 因为接口描述写的是"JSON 数组，每项：body、
    # subject、channel"，压根没出现"工单"两个字，纯语义救不回来。
    #
    # 现在改成分层判断：
    # 1. 路径/字段名精确匹配（最可靠）—— /api/tickets ↔ 工单
    # 2. 中文子串匹配
    # 3. 语义兜底（前两者都不中时才用，且门槛更低）
    ENTITY_EN_MAP = {
        "工单": ["ticket", "tickets"],
        "派单": ["dispatch", "assignment"],
        "规则": ["config", "configs", "rule", "rules"],
        "日志": ["log", "logs", "task", "tasks"],
        "术语": ["glossar", "term", "terms"],
        "批次": ["batch", "batches"],
        "文档": ["doc", "docs", "document", "file", "files"],
        "用户": ["user", "users"],
        "订单": ["order", "orders"],
        "商品": ["product", "products", "item", "items"],
        "会议": ["meeting", "meetings", "room", "rooms"],
        "论文": ["paper", "thesis", "document"],
        "简历": ["resume", "cv"],
        "审核": ["review", "audit"],
        "指标": ["metric", "metrics", "stat", "stats"],
        "任务": ["task", "tasks", "job", "jobs"],
    }

    for c in contract:
        entity = (c.get("entity") or "").strip()
        if not entity:
            continue

        # 实体名可能带英文括注，拆出来
        ens = re.findall(r"[（(]([A-Za-z][A-Za-z0-9_]*)", entity)
        zh = re.sub(r"[（(].*?[)）]", "", entity).strip()

        # --- 判据 1：路径里有没有对应的英文词 ---
        probes: list[str] = [e.lower() for e in ens]
        for kw, mapping in ENTITY_EN_MAP.items():
            if kw in zh:
                probes.extend(mapping)
        # 中文名按 2 字切分，用于字段名比对（如「任务与日志」→「任务」「日志」）
        zh_parts = [p for p in re.split(r"[与和、及]", zh) if len(p) >= 2]
        for p in zh_parts:
            for kw, mapping in ENTITY_EN_MAP.items():
                if kw in p:
                    probes.extend(mapping)

        path_text = " ".join(
            f"{a.get('path','')} {a.get('req','')} {a.get('resp','')}".lower()
            for a in apis
        )
        hit_path = any(p in path_text for p in dict.fromkeys(probes) if p)

        # --- 判据 2：中文子串 ---
        hit_zh = bool(zh and len(zh) >= 2 and zh in path_text)
        if not hit_zh and zh_parts:
            hit_zh = any(p in path_text for p in zh_parts)

        if hit_path or hit_zh:
            continue  # 明确有对应接口，不报

        # --- 判据 3：语义兜底 ---
        sem = _sem_cache.get(f"entity::{entity}")
        if sem is not None:
            covered, score, matched = sem
            if not covered:
                report.add("warn", "CON-004", f"数据实体「{entity}」",
                           f"接口里找不到对应（路径无关键词，语义最高 {score:.2f}）",
                           "确认这个实体靠哪个接口读写")
            continue

        report.add("warn", "CON-004", f"数据实体「{entity}」",
                   "接口里没有明显的对应路径，可能缺 CRUD",
                   "确认这个实体靠哪个接口读写")

    # ---- 4. 验收标准是否都有支撑 ----
    if len(acceptance) > len(apis) + len(tasks):
        report.add("info", "CON-005", "acceptance",
                   f"{len(acceptance)} 条验收标准，但只有 {len(apis)} 接口 + {len(tasks)} 任务支撑",
                   "确认每条验收标准都有实现手段")

    # ---- 5. 非目标是否被误实现 ----
    for ng in (prd.get("non_goals") or []):
        text = str(ng)
        keywords = [k for k in re.split(r"[的与和、（）()\s]+", text) if len(k) >= 3]
        for k in keywords:
            if k in api_text:
                report.add("warn", "CON-006", f"非目标「{text[:20]}」",
                           f"接口里出现了关键词「{k}」，可能实现了不该做的功能")
                break


def check_exec_internal(ex: dict, report: Report) -> None:
    """落地包内部的自洽性。"""
    tasks = ex.get("tasks") or []
    apis = ex.get("api_spec") or []
    samples = ex.get("code_samples") or []
    tree = ex.get("file_tree") or []

    if not tasks:
        report.add("error", "EXEC-001", "tasks", "没有任务拆解")

    # 任务依赖必须指向存在的任务
    titles = {(t.get("title") or "").strip() for t in tasks}
    dangling = []
    for t in tasks:
        dep = (t.get("depends") or "").strip()
        if dep and dep not in titles and dep not in ("无", "-", "none", "None", "—"):
            dangling.append((t.get("title") or "", dep))
    if dangling:
        # 用 warn：依赖名常见于"模型写了相近但不完全一致的标题"，
        # 研发看图时能自己判断，不构成阻塞
        sample = "；".join(f"「{a[:18]}」→「{b[:22]}」" for a, b in dangling[:3])
        report.add("warn", "EXEC-002", "tasks",
                   f"{len(dangling)} 条任务的依赖名与实际任务标题不一致：{sample}",
                   "核对依赖关系；若为标题截断导致可忽略")

    # 代码骨架的路径必须出现在目录结构里
    if tree and samples:
        tree_text = "\n".join(str(t) for t in tree)
        for s in samples:
            path = (s.get("path") or "").replace("\\", "/")
            if path and path not in tree_text:
                # 检查目录是否在
                parent = "/".join(path.split("/")[:-1])
                if parent and parent not in tree_text:
                    report.add("warn", "EXEC-003", f"代码骨架 `{path}`",
                               "路径不在 file_tree 里，研发可能放错位置")

    # 代码骨架的依赖是否声明
    if samples:
        imports = set()
        for s in samples:
            code = s.get("code") or ""
            for m in re.finditer(r"^\s*(?:from|import)\s+([a-zA-Z_][\w]*)", code, re.M):
                mod = m.group(1)
                if mod not in ("os", "sys", "json", "re", "typing", "datetime",
                               "pathlib", "collections", "dataclasses", "enum",
                               "asyncio", "time", "hashlib", "uuid"):
                    imports.add(mod)
        # 常见框架不算问题
        known = {"fastapi", "uvicorn", "httpx", "pydantic", "psycopg", "redis",
                 "celery", "sqlalchemy", "numpy", "torch", "transformers"}
        third_party = imports - known
        if third_party:
            report.add("warn", "EXEC-004", "code_samples",
                       f"代码骨架引用了未声明依赖：{', '.join(sorted(third_party))}",
                       "在落地包里补充 requirements.txt 或改用标准库")


def check_all(prd: dict, ex: dict) -> Report:
    """跑全部检查（同步版，只用字符串匹配）。

    需要语义匹配时用 verify_async()。
    """
    r = Report()
    check_prd(prd, r)
    # PRD 内部自洽性 —— 不需要落地包，生成完 PRD 就能查
    check_metric_consistency(prd, r)
    check_feature_vs_nongoal(prd, r)
    if ex:
        check_exec_internal(ex, r)
        check_consistency(prd, ex, r)
    return r


def check_prd_only(prd: dict) -> Report:
    """只检查 PRD 自身（生成 PRD 后立刻调用，不等落地包）。

    为什么单独开一个入口：
    实测发现「指标数学矛盾」「P0 与非目标冲突」这两类问题，
    原来要等到落地阶段才被交叉评审发现，那时 PRD 已经定稿，
    改起来成本高。

    现在 PRD 一生成就查，发现问题能当场修正。
    """
    r = Report()
    check_prd(prd, r)
    check_metric_consistency(prd, r)
    check_feature_vs_nongoal(prd, r)
    return r


async def verify_async(prd: dict, ex: dict, vectors=None) -> Report:
    """带语义匹配的完整检查。

    流程：
    1. 先用向量把「P0 功能名」和「接口+任务」做语义对齐，结果放 _sem_cache
    2. 再跑同步规则检查（此时会优先读语义结果）
    3. 最后跑纯规则项（PRD 自身完整性、落地包内部一致性）

    vectors 为 None 时退化为纯字符串匹配（向量服务不可用也能工作）。
    """
    global _sem_cache
    _sem_cache = {}

    if vectors is not None and ex:
        try:
            # 构造候选池：接口的 路径+请求+响应，以及任务标题
            api_items = []
            for a in (ex.get("api_spec") or []):
                label = f"{a.get('method','')} {a.get('path','')} {a.get('req','')[:40]}"
                api_items.append(label.strip())
            task_items = [(t.get("title") or "").strip() for t in (ex.get("tasks") or [])]
            candidates = [c for c in api_items + task_items if c]

            if candidates:
                # P0 功能的覆盖判定
                feats = [
                    f.get("name", "").strip()
                    for f in (prd.get("mvp_features") or [])
                    if f.get("priority") == "P0" and f.get("name")
                ]
                matched = await vectors.match_many(feats, candidates, threshold=0.0)
                for name in feats:
                    hits = matched.get(name) or []
                    if hits:
                        best = hits[0]
                        _sem_cache[name] = (
                            best["score"] >= 0.60,
                            best["score"],
                            best["text"],
                        )
                    else:
                        _sem_cache[name] = (False, 0.0, "")

                # 数据实体 → 接口的覆盖判定
                for c in (prd.get("data_contract") or []):
                    entity = (c.get("entity") or "").strip()
                    if not entity or not api_items:
                        continue
                    em = await vectors.match_many([entity], api_items, threshold=0.0)
                    hits = em.get(entity) or []
                    if hits:
                        best = hits[0]
                        _sem_cache[f"entity::{entity}"] = (
                            best["score"] >= 0.55,
                            best["score"],
                            best["text"],
                        )
        except Exception as e:  # noqa: BLE001
            print(f"[verify] 语义匹配失败，退回字符串匹配：{type(e).__name__}: {e}")
            _sem_cache = {}

    return check_all(prd, ex)
