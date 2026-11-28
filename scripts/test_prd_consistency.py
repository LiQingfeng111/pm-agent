"""PRD 自洽性规则（PRD-007 ~ PRD-012）的回归测试。

这几条规则都是在真实项目上发现的硬伤，改成用例防止回退。

跑法：
    python scripts/test_prd_consistency.py
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app import verify  # noqa: E402

NEW_CODES = ("PRD-007", "PRD-008", "PRD-009", "PRD-010", "PRD-011", "PRD-012")


def run(prd: dict) -> list:
    r = verify.check_prd_only(prd)
    return [i for i in r.issues if i.code in NEW_CODES]


def base(**kw) -> dict:
    d = {
        "mvp_features": [{"name": "审核", "priority": "P0", "desc": ""}],
        "non_goals": ["不做甲方案"],
        "metrics": [],
    }
    d.update(kw)
    return d


CASES = [
    # (名称, PRD, 期望命中的规则代码集合)
    (
        "逐题 90% 却要求整份通过率 70%（0.9^10=34.9%）",
        base(metrics=[
            {"name": "逐题一致率", "target": "≥90%", "how": "抽样"},
            {"name": "整份通过率", "target": "≥70%", "how": "统计"},
        ], mvp_features=[{"name": "批改", "priority": "P0", "desc": "一份 10 题"}]),
        {"PRD-007"},
    ),
    (
        "逐题 98% 却要求术语一致性 100%（0.98^10=81.7%）",
        base(metrics=[
            {"name": "翻译准确率", "target": "≥98%", "how": "抽样"},
            {"name": "术语一致性达标率", "target": "100%", "how": "统计"},
        ], mvp_features=[{"name": "翻译", "priority": "P0", "desc": "一份 10 篇"}]),
        {"PRD-007"},
    ),
    (
        "单题 60 秒但整份只给 20 秒",
        base(metrics=[
            {"name": "单题判定耗时", "target": "60 秒", "how": "埋点"},
            {"name": "整份处理耗时", "target": "20 秒", "how": "埋点"},
        ]),
        {"PRD-008"},
    ),
    (
        "日均 2000 张 × 单张 45 秒 = 25 小时，班次装不下",
        base(metrics=[
            {"name": "日均处理量", "target": "每天 2000 张", "how": "埋点"},
            {"name": "单张耗时", "target": "每张 45 秒", "how": "埋点"},
        ]),
        {"PRD-010"},
    ),
    (
        "基线 260 张 × 160 秒 = 11.6 小时，超过班次",
        base(metrics=[
            {"name": "日均处理量", "target": "从 260 张提升到 500 张", "how": "统计"},
            {"name": "单张耗时", "target": "从 160 秒降到 45 秒以内", "how": "埋点"},
        ]),
        {"PRD-012"},
    ),
    (
        "P0 功能名里出现非目标核心词（字面重合）",
        base(mvp_features=[{"name": "作文评分", "priority": "P0", "desc": ""}],
             non_goals=["不做作文评分"]),
        {"PRD-009"},
    ),
    (
        "P0 与非目标只是语义相近、字面不同 → 规则抓不到（靠交叉评审）",
        base(mvp_features=[{"name": "作文自动打分", "priority": "P0", "desc": ""}],
             non_goals=["不做作文评分"]),
        set(),
    ),
    # ---- 以下是不该报警的（防误报） ----
    (
        "正常指标，不该报",
        base(metrics=[
            {"name": "日均处理量", "target": "每天 100 单", "how": "埋点"},
            {"name": "单张耗时", "target": "每张 60 秒", "how": "埋点"},
        ]),
        set(),
    ),
    (
        "使用率不是准确率，不参与数学验证",
        base(metrics=[
            {"name": "讲评清单使用率", "target": "≥80%", "how": "埋点"},
            {"name": "教师复核通过率", "target": "≥70%", "how": "统计"},
        ]),
        set(),
    ),
    (
        "非目标里的「只交付 X」不该被当排除项",
        base(mvp_features=[{"name": "Markdown 导出", "priority": "P0", "desc": ""}],
             non_goals=["不做 PDF 还原排版，只交付 Markdown 文件"]),
        set(),
    ),
    (
        "月处理量不按日班次验证",
        base(metrics=[
            {"name": "月处理量", "target": "每月 100 件", "how": "统计"},
            {"name": "单份时长", "target": "每份 1800 秒", "how": "埋点"},
        ]),
        set(),
    ),
    (
        "AI 自动分诊低占用率，不该报",
        base(metrics=[
            {"name": "日均分诊量", "target": "每天 300 单", "how": "埋点"},
            {"name": "单张分诊耗时", "target": "每张 10 秒", "how": "埋点"},
        ]),
        set(),
    ),
    (
        "目标侧合理时不因基线口径报警",
        base(metrics=[
            {"name": "日均文案量", "target": "每天 20 份", "how": "统计"},
            {"name": "单份处理时长", "target": "从 30 分钟降到 5 分钟以内", "how": "埋点"},
        ]),
        set(),
    ),
    (
        "确定性规则类 100% 指标不适用概率衰减",
        base(metrics=[
            {"name": "术语符合率", "target": "≥98%（中译法与官方词表一致的出现次数占比）", "how": "统计"},
            {"name": "单篇文档内术语一致率",
             "target": "100%（同一术语在同篇内只出现一种译法）", "how": "规则校验"},
        ]),
        set(),
    ),
]


def main() -> int:
    ok = bad = 0
    for name, prd, want in CASES:
        got = {i.code for i in run(prd)}
        if got == want:
            ok += 1
            print(f"  ✓ {name}")
        else:
            bad += 1
            print(f"  ✗ {name}")
            print(f"      期望 {want or '无'}，实得 {got or '无'}")
            for i in run(prd):
                print(f"        [{i.level}] {i.code} {i.detail[:80]}")

    print(f"\n{ok} 通过 / {bad} 失败 / 共 {len(CASES)}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
