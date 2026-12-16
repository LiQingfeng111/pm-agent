"""生成「基线 vs 本项目」对比配图。

按五步流程：
1. 先画内容结构图（组件清单 + 改动清单）—— 见下方 CONTENT 常量
2. 布局骨架：两条横向架构带，上下对齐
3. 写 prompt（含必须显式列出的改动）
4. 迭代修正（看图指出问题，改 prompt 再生成）
5. 用图生图继承风格

API：https://aiacc.space / gpt-image-2.5-sunburst

用法：
    python scripts/gen_compare_image.py           # 生成 v1（文生图）
    python scripts/gen_compare_image.py --ref a.png   # 图生图（继承风格）
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = os.getenv("PM_IMAGE_API", "https://aiacc.space/v1/images/generations")
MODEL = os.getenv("PM_IMAGE_MODEL", "gpt-image-2.5-sunburst")
SIZE = os.getenv("PM_IMAGE_SIZE", "1536x1024")
KEY = os.getenv("PM_IMAGE_KEY", "").strip()  # 从环境变量读，不写进仓库

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images" / "baseline-vs-ours.png"

# ============ 第 1 步：内容结构图 ============
CONTENT = """
┌─────────────────────────────────────────────────────┐
│  标题：Single-Shot LLM Chat (Baseline) vs PM Agent (Ours)  │
├────────────────────┬────────────────────────────────┤
│  基线（红）         │  我们的（绿）                    │
│  ──────────        │  ──────────                    │
│  ONE PROMPT        │  CLARIFY (3 Qs, SLOTS)         │
│  NO MEMORY         │  PRD + SELF-CHECK 22 RULES      │
│  SELF-REVIEW: NONE │  BLUEPRINT + STACK              │
│  ONE SHOT          │  PARALLEL EXEC                  │
│                    │  DELIVER + TRACE                │
├────────────────────┴────────────────────────────────┤
│  结果条：1 model call / 0 rules / 0 trace / unverifiable  │
│       vs  5 stages / 22 rules / 12 LLM calls / JSONL trace │
└─────────────────────────────────────────────────────┘
"""

# ============ 第 3 步：prompt（改动必须显式列出）============
PROMPT = """Hand-drawn flat illustration style, clean white background, thin charcoal outlines,
soft muted palette (pale red for the baseline band, pale green for our band),
rounded rectangles, simple flat icons, small English labels only.
No gradients, no 3D, no photorealism.

LAYOUT: two full-width horizontal architecture bands stacked vertically.
Upper band = "Single-Shot LLM Chat (Baseline)" pale red border.
Lower band = "PM Agent (Ours)" pale green border.
Every lower component sits directly BELOW the corresponding upper component.
NO vertical column of arrows between the bands.

UPPER BAND (baseline): 4 stages:
  1 ONE PROMPT (speech bubble) -> 2 NO MEMORY (chat bubble) ->
  3 SELF-REVIEW: NONE (magnifier over a messy paragraph) -> 4 ONE SHOT (door with ?)
  Hanging panels above: "Temporary Context", "No Validation"
  Result bar: sad face, "1 model call", "0 rules", "0 trace", "unverifiable", low red bars

LOWER BAND (ours): 5 stages aligned to the upper band:
  1 CLARIFY (3 Qs, SLOTS) -> 2 PRD + SELF-CHECK 22 RULES ->
  3 BLUEPRINT + STACK (a chain lock holding a gear and a python snake) ->
  4 PARALLEL EXEC (twin-lane conveyor with two robots) -> 5 DELIVER + TRACE (package with check)
  Hanging panels above: "Hybrid RAG: Semantic + Keyword -> RRF" (two databases merging),
  "pgvector + bge-m3" (vector cube), "Full History 30k Tokens" (stacked papers),
  "LLM Cross-Review" (magnifier with speech bubble)
  Result bar: smiling face, "5 stages", "22 rules", "12 LLM calls", "full JSONL trace",
  "7/7 turns", ascending green bars

REQUIRED CHANGE CALLOUTS (each drawn with icon + short English label):
  1. Clarify loop — question card with 3 options, label "SLOT-FILLING"
  2. Self-check — checklist with green ticks, label "22 DETERMINISTIC RULES"
  3. Hybrid RAG — two databases merging, label "HYBRID RAG: SEMANTIC + KEYWORD -> RRF"
  4. Context isolation — shield around a document, label "CONTEXT ISOLATION"
  5. Claim change — old number arrow to new number, label "OVERWRITE OLD NUMBER"
  6. Trace — timeline with model-call markers, label "FULL TRACE 12 CALLS"
  7. Delivery — zip folder with code + API list, label "EXEC PACKAGE"

STYLE: same hand-drawn flat illustration throughout; icons and short English labels dominate;
all English spelling MUST be correct; exactly two horizontal bands; no extra rows;
no center arrow column; generous white space."""


def call(prompt: str, image_path: Path | None = None) -> bytes:
    """调生图 API。返回图片字节。"""
    body: dict = {"model": MODEL, "prompt": prompt, "size": SIZE}
    if image_path:
        body["image"] = (
            "data:image/png;base64," + base64.b64encode(image_path.read_bytes()).decode()
        )
    data = json.dumps(body).encode()

    req = urllib.request.Request(
        API,
        data=data,
        headers={
            "Authorization": f"Bearer {KEY}",
            "Content-Type": "application/json",
            # 必须带浏览器 UA，否则 Cloudflare 返回 1010
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")

    d = json.loads(raw)
    item = (d.get("data") or [{}])[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        # 下载可能被 CDN 403，用与上面相同的 UA
        req2 = urllib.request.Request(
            item["url"], headers={"User-Agent": req.headers["User-Agent"]}
        )
        with urllib.request.urlopen(req2, timeout=300) as r:
            return r.read()
    raise SystemExit(f"未取到图片: {raw[:400]}")


def main() -> int:
    ref = None
    if "--ref" in sys.argv:
        i = sys.argv.index("--ref")
        if i + 1 < len(sys.argv):
            ref = Path(sys.argv[i + 1])

    print(f"生成中…（{'图生图 ' + str(ref) if ref else '文生图'}）")
    png = call(PROMPT, ref)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(png)
    print(f"已保存 {OUT}  ({len(png)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
