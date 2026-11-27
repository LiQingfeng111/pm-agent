"""用 matplotlib 手绘系统架构图（PNG）。

为什么不用 Mermaid 生成：
Mermaid 的自动布局对"多子图 + 跨层回退"处理不好 ——
实测 flowchart TD 会把节点绕成一团，LR 也有大量交叉线。

这里手写坐标，布局完全可控。配合 Mermaid 版本一起提供：
- PNG 用于 README 首屏（GitHub 直接显示）
- Mermaid 用于 docs/ARCHITECTURE.md（可缩放、可交互）

用法：python scripts/draw_architecture.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon

import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images" / "architecture.png"

# ---------------------------------------------------------------------------
# 中文字体：优先用系统里的雅黑/黑体，否则回退
# ---------------------------------------------------------------------------
for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC"):
    try:
        font_manager.findfont(name, fallback_to_default=False)
        plt.rcParams["font.sans-serif"] = [name]
        break
    except Exception:  # noqa: BLE001
        continue
plt.rcParams["axes.unicode_minus"] = False

# ---------------------------------------------------------------------------
# 配色
# ---------------------------------------------------------------------------
C = {
    "bg": "#0c1017",
    "layer_bg": "#131c2b",
    "layer_edge": "#243044",
    "entry": "#4f8cff",
    "state": "#5b8dff",
    "cap": "#8b6bff",
    "guard": "#35d29a",
    "store": "#5ac8fa",
    "out": "#e8eef7",
    "text": "#e8eef7",
    "text_dim": "#8fa3bd",
    "line": "#3a4f6c",
    "line_dim": "#2a3a50",
}

W, H = 22.0, 12.6          # 画布尺寸（英寸）
fig, ax = plt.subplots(figsize=(W, H), dpi=140)
ax.set_xlim(0, W)
ax.set_ylim(0, H)
ax.axis("off")
fig.patch.set_facecolor(C["bg"])
ax.set_facecolor(C["bg"])


# ---------------------------------------------------------------------------
# 绘制工具
# ---------------------------------------------------------------------------

def layer(x, y, w, h, title, sub=""):
    """层背景框。"""
    ax.add_patch(
        FancyBboxPatch(
            (x, y), w, h,
            boxstyle="round,pad=0.02,rounding_size=0.14",
            linewidth=1.0, edgecolor=C["layer_edge"], facecolor=C["layer_bg"],
            zorder=1, alpha=0.92,
        )
    )
    ax.text(x + 0.22, y + h - 0.28, title, fontsize=10.5, color=C["text_dim"],
            weight="bold", va="top", ha="left", zorder=5)
    if sub:
        ax.text(x + 0.22, y + h - 0.58, sub, fontsize=8, color="#5b6b80",
                va="top", ha="left", zorder=5)


def node(x, y, w, h, label, sub="", color=C["cap"], shape="rect", fs=9.2):
    """节点。shape: rect | diamond | round"""
    cx, cy = x + w / 2, y + h / 2
    if shape == "diamond":
        pts = [(cx, y + h), (x + w, cy), (cx, y), (x, cy)]
        ax.add_patch(Polygon(pts, closed=True, facecolor="#1a2333",
                             edgecolor=color, linewidth=1.6, zorder=3))
    else:
        rs = 0.18 if shape == "round" else 0.09
        ax.add_patch(
            FancyBboxPatch(
                (x, y), w, h,
                boxstyle=f"round,pad=0.02,rounding_size={rs}",
                linewidth=1.5, edgecolor=color, facecolor="#1a2333", zorder=3,
            )
        )
    ty = cy + (0.16 if sub else 0)
    ax.text(cx, ty, label, fontsize=fs, color=C["text"], ha="center", va="center",
            weight="semibold", zorder=4)
    if sub:
        ax.text(cx, cy - 0.2, sub, fontsize=7.4, color="#7d8fa8", ha="center",
                va="center", zorder=4)


def arrow(p1, p2, label="", color=C["line"], dashed=False, rad=0.0, lw=1.25, fs=7.6):
    """连线。rad 控制弧度，正数向右弯。"""
    style = (0, (4, 3)) if dashed else "solid"
    ax.add_patch(
        FancyArrowPatch(
            p1, p2,
            connectionstyle=f"arc3,rad={rad}",
            arrowstyle="-|>", mutation_scale=11,
            linewidth=lw, color=color, linestyle=style,
            shrinkA=2, shrinkB=2, zorder=2,
        )
    )
    if label:
        mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
        ax.text(mx, my + 0.12, label, fontsize=fs, color="#7d8fa8",
                ha="center", va="bottom", zorder=6,
                bbox=dict(boxstyle="round,pad=0.16", fc=C["bg"], ec="none", alpha=0.9))


# ===========================================================================
# 布局：六层横向排布，从左到右
# ===========================================================================

# ---- 1. 入口层 ----
layer(0.35, 8.30, 3.15, 2.10, "入口", "用户 → HTTP")
node(0.62, 9.02, 1.28, 0.56, "用户输入", "一句话想法", C["entry"])
node(2.22, 9.02, 1.02, 0.56, "FastAPI", "SSE 流式", C["entry"])
arrow((1.90, 9.30), (2.22, 9.30))
node(0.60, 8.42, 2.62, 0.44, "React 前端 · 边收边渲染", "", C["entry"], fs=8.4)

# ---- 2. 编排层（五阶段状态机）----
layer(3.75, 7.30, 9.62, 3.30, "编排 · 五阶段状态机（engine.py）", "")

STAGES = [
    ("① 澄清", "8 维槽位", 3.98),
    ("② PRD", "15 字段", 5.86),
    ("③ 方案", "图 + 选型", 7.74),
    ("④ 对齐", "确认 / 改", 9.62),
    ("⑤ 落地包", "任务+接口+代码", 11.50),
]
SW, SH, SY = 1.72, 0.72, 8.15
for label, sub, x in STAGES:
    node(x, SY, SW, SH, label, sub, C["state"])

# 阶段之间的流转
LABELS = ["ready", "认可", "", "aligned"]
for i in range(4):
    x1 = STAGES[i][2] + SW
    x2 = STAGES[i + 1][2]
    arrow((x1, SY + SH / 2), (x2, SY + SH / 2), LABELS[i])

# 回退：对齐 → 方案
arrow((STAGES[3][2] + SW / 2, SY), (STAGES[2][2] + SW / 2, SY), "要改",
      color="#ffb454", dashed=True, rad=-0.55)

# stage 路由菱形
node(4.55, 9.42, 1.42, 0.60, "", "", C["state"], shape="diamond")
ax.text(4.55 + 0.71, 9.74, "当前", fontsize=8.2, color=C["text"], ha="center", weight="semibold")
ax.text(4.55 + 0.71, 9.54, "stage?", fontsize=8.6, color=C["text"], ha="center", weight="semibold")

arrow((3.24, 9.30), (4.55, 9.68))
for label, x in [("discovery", STAGES[0][2]), ("prd", STAGES[1][2]),
                 ("blueprint", STAGES[2][2]), ("aligned", STAGES[3][2]),
                 ("done", STAGES[4][2])]:
    arrow((5.97, 9.58), (x + SW / 2, SY + SH), label, rad=0.08, fs=6.8)

# ---- 3. 能力层 ----
layer(3.75, 5.45, 9.62, 1.85, "能力层 · 按阶段调用", "外部服务 + 模型，失败均有降级策略")

CAPS = [
    ("LLM 分析需求", "生成追问", 3.98),
    ("检索行业基准", "网页检索", 5.86),
    ("向量复用 + 网页 + GitHub", "LLM 画图 + 选型", 7.74, 2.0),
    ("LLM 判断意图", "认可/要改", 10.05),
    ("LLM 拆任务 + 写代码", "两次调用", 11.90, 1.55),
]
for item in CAPS:
    label, sub, x = item[0], item[1], item[2]
    w = item[3] if len(item) > 3 else 1.72
    node(x, 5.80, w, 0.62, label, sub, C["cap"], fs=8.2)

# 阶段 → 能力（虚线）
for i, cap in enumerate(CAPS):
    stage_x = STAGES[min(i, 4)][2] + SW / 2
    cap_x = cap[2] + (cap[3] if len(cap) > 3 else 1.72) / 2
    arrow((stage_x, SY), (cap_x, 6.42), "", color=C["line_dim"], dashed=True, lw=0.9)

# ---- 4. 质量保障层 ----
layer(13.65, 7.35, 4.55, 3.15, "质量保障 · 落地阶段专属", "规则 + 模型双重校验")

node(13.85, 8.95, 1.6, 0.7, "", "", C["guard"], shape="diamond")
ax.text(13.85 + 0.8, 9.34, "规则自检", fontsize=8.6, color=C["text"], ha="center", weight="semibold")
ax.text(13.85 + 0.8, 9.08, "16 条", fontsize=7.6, color="#7d8fa8", ha="center")

node(15.90, 9.30, 1.95, 0.54, "LLM-3 带问题重生成", "最多 2 轮", C["guard"], fs=8.0)
arrow((15.45, 9.30), (15.90, 9.57), "有阻塞", fs=7.0)
arrow((16.88, 9.30), (15.45, 8.95), "重检", color="#ffb454", dashed=True, rad=0.45, fs=7.0)

node(15.90, 8.28, 1.95, 0.54, "LLM-4 交叉评审", "查语义矛盾", C["guard"], fs=8.0)
arrow((14.65, 8.95), (15.90, 8.55), "通过", fs=7.0)

# 落地包 → 自检
arrow((STAGES[4][2] + SW, SY + SH / 2), (13.85, 9.30), "", rad=0.12)

# ---- 5. 存储层（底部横条）----
layer(3.75, 3.35, 9.6, 1.85, "存储 · PostgreSQL 16 + pgvector", "9 张表：6 业务 + 3 向量")

STORES = [
    ("projects / messages", "versions", 3.98, 2.1),
    ("memories", "长期记忆", 6.28, 1.5),
    ("search_cache / hits", "检索缓存", 7.98, 1.9),
    ("pgvector 1024 维", "3 张向量表", 10.08, 1.75),
    ("GitHub / 360", "外部检索源", 12.03, 1.55),
]
for label, sub, x, w in STORES:
    node(x, 3.72, w, 0.62, label, sub, C["store"], fs=8.0)

# 能力层 ↔ 存储（虚线双向）
arrow((4.84, 5.80), (5.03, 4.34), "", color=C["line_dim"], dashed=True, lw=0.9)
arrow((7.0, 5.80), (8.9, 4.34), "读缓存", color=C["line_dim"], dashed=True, lw=0.9, rad=-0.1)
arrow((9.5, 5.80), (10.9, 4.34), "语义复用", color=C["line_dim"], dashed=True, lw=0.9, rad=-0.1)
arrow((12.6, 5.80), (12.8, 4.34), "", color=C["line_dim"], dashed=True, lw=0.9)

# ---- 6. 产出层 ----
layer(14.0, 3.15, 4.25, 2.85, "产出 · 自动落盘", "")

OUTS = [
    ("PRD.md", "需求文档", 14.22, 4.55),
    ("方案与选型.md", "工作流 + 技术栈", 14.22, 3.83),
    ("落地包.md", "任务 + 接口 + 验收", 14.22, 3.11),
    ("代码骨架", "3 个可跑的最小实现", 14.22, 2.39),
]
for label, sub, x, y in OUTS:
    node(x, y, 3.75, 0.58, label, sub, C["out"], fs=8.4)

# 交叉评审 → 产出
for _, _, _, y in OUTS:
    arrow((17.88, 8.28), (18.1, y + 0.58), "", color=C["out"], lw=1.0, rad=0.04)

# ---------------------------------------------------------------------------
# 标题与说明
# ---------------------------------------------------------------------------
ax.text(0.35, 12.15,
        "PM Agent · 系统架构",
        fontsize=19, color=C["text"], weight="bold", va="top")
ax.text(0.35, 11.68,
        "五阶段状态机 + 分层上下文 + 规则自检 · 模型只负责措辞，节奏与判定由代码控制",
        fontsize=9.8, color=C["text_dim"], va="top")

# 图例
lx, ly = 0.35, 7.05
ax.text(lx, ly + 0.42, "图例", fontsize=8.6, color=C["text_dim"], weight="bold")
legend = [
    ("入口", C["entry"]),
    ("状态阶段", C["state"]),
    ("能力调用", C["cap"]),
    ("质量保障", C["guard"]),
    ("存储", C["store"]),
]
for i, (name, col) in enumerate(legend):
    yy = ly + 0.08 - i * 0.34
    ax.add_patch(FancyBboxPatch((lx, yy), 0.3, 0.2,
                                boxstyle="round,pad=0.01,rounding_size=0.04",
                                linewidth=1.3, edgecolor=col, facecolor="#1a2333"))
    ax.text(lx + 0.42, yy + 0.1, name, fontsize=7.8, color=C["text_dim"], va="center")

ax.text(lx, ly - 1.35, "实线 = 流程流转", fontsize=7.6, color="#5b6b80")
ax.text(lx, ly - 1.62, "虚线 = 数据依赖", fontsize=7.6, color="#5b6b80")
ax.text(lx, ly - 1.89, "菱形 = 判定点", fontsize=7.6, color="#5b6b80")

# 底部说明
ax.text(0.35, 0.28,
        "生成命令：python scripts/draw_architecture.py   "
        "|  Mermaid 版本见 docs/ARCHITECTURE.md",
        fontsize=7.4, color="#3f4d60", va="bottom")

OUT.parent.mkdir(parents=True, exist_ok=True)
plt.savefig(OUT, facecolor=C["bg"], bbox_inches="tight", pad_inches=0.22)
print(f"已生成 {OUT}")
print(f"  尺寸 {W}x{H} 英寸 @140dpi")
