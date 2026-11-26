"""移除指定文件的 UTF-8 BOM。

PowerShell 的 Set-Content -Encoding UTF8 会写 BOM，
Python 3 遇到 BOM 会报 SyntaxError（不支持 U+FEFF 开头）。
这个脚本用于修复，可重复运行。
"""
from __future__ import annotations

import sys
from pathlib import Path

BOM = b"\xef\xbb\xbf"


def strip_bom(path: Path) -> bool:
    data = path.read_bytes()
    if data.startswith(BOM):
        path.write_bytes(data[len(BOM):])
        return True
    return False


def main() -> int:
    targets = sys.argv[1:] or [
        "app/engine.py", "app/context.py", "app/config.py",
        "app/store_pg.py", "app/prompts.py", "app/embed.py",
        "app/vector_service.py", "app/main.py", "app/search.py",
        "app/github.py", "app/llm.py",
    ]
    fixed = 0
    for t in targets:
        p = Path(t)
        if not p.exists():
            continue
        if strip_bom(p):
            print(f"  已修复 BOM: {t}")
            fixed += 1
    print(f"共修复 {fixed} 个文件")

    # 顺便验证全部 Python 文件语法
    import ast
    bad = []
    for p in Path("app").glob("*.py"):
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError as e:
            bad.append(f"{p}: {e.msg} (line {e.lineno})")
    if bad:
        print("语法错误：")
        for b in bad:
            print("  " + b)
        return 1
    print("全部 Python 文件语法通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
