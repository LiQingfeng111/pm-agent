"""验证自检器：用历史数据跑一遍，输出到文件避免控制台编码问题。"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, ".")

from app import verify


def main() -> int:
    prd = json.load(open("data/_exp_prd.json", encoding="utf-8-sig"))
    ex = json.load(open("data/_exp_exec.json", encoding="utf-8-sig"))

    r = verify.check_all(prd, ex)
    d = r.to_dict()

    lines = []
    lines.append(f"结论: {'可交付' if d['ok'] else '存在阻塞'}")
    lines.append(f"error={d['errors']} warn={d['warns']}")
    lines.append("")
    for i in d["issues"]:
        mark = {"error": "X", "warn": "!", "info": "i"}[i["level"]]
        lines.append(f"[{mark}] {i['code']}  {i['where']}")
        lines.append(f"    {i['detail']}")
        if i["fix_hint"]:
            lines.append(f"    -> {i['fix_hint']}")

    out = "\n".join(lines)
    with open("data/_verify_result.txt", "w", encoding="utf-8") as f:
        f.write(out)
    print(f"结果已写入 data/_verify_result.txt（{len(d['issues'])} 条问题）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
