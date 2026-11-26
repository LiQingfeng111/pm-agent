"""实验 B：让模型按 PRD 真的写出可运行代码，再用测试验证。

这是"可执行性"最硬的检验方式：
不是问模型"这方案行不行"，而是让它动手做，然后跑测试看能不能过。

设计：
1. 给模型 PRD + 接口契约 + 验收标准
2. 让它实现一个「术语校验」模块（PRD 里的核心 P0 功能）
3. 用真实的测试用例验证：术语一致率统计是否正确
4. 按通过率评分

考点是 PRD 是否**信息足够**让实现者做出正确的东西。
如果模型实现有偏差，可能是 PRD 描述不清，也可能是模型能力不足 —— 两者要分开。
"""
from __future__ import annotations

import asyncio
import json
import sys

sys.path.insert(0, ".")

from app.llm import llm


def load(name: str) -> dict:
    with open(f"data/_{name}.json", encoding="utf-8-sig") as f:
        return json.load(f)


# 从 PRD 里摘出「术语校验」相关的全部信息，原样给模型
def build_context(prd: dict, ex: dict) -> str:
    # PRD 里与该功能相关的部分
    feat = next(
        (f for f in prd.get("mvp_features", []) if "校验" in f.get("name", "") or "术语" in f.get("name", "")),
        None,
    )
    metric = next(
        (m for m in prd.get("metrics", []) if "一致" in m.get("name", "")),
        None,
    )
    contract = [c for c in prd.get("data_contract", []) if "术语" in c.get("entity", "") or "Glossary" in c.get("entity", "")]
    api = [a for a in ex.get("api_spec", []) if "glossar" in a.get("path", "").lower() or "segment" in a.get("path", "").lower()]
    code = [c for c in ex.get("code_samples", []) if "checker" in c.get("path", "")]
    acc = [a for a in ex.get("acceptance", []) if "术语" in a or "一致" in a]

    return f"""## PRD 中的功能描述
{json.dumps(feat, ensure_ascii=False, indent=2)}

## PRD 中的成功指标
{json.dumps(metric, ensure_ascii=False, indent=2)}

## PRD 中的数据契约
{json.dumps(contract, ensure_ascii=False, indent=2)}

## 接口契约
{json.dumps(api, ensure_ascii=False, indent=2)}

## 验收标准
{json.dumps(acc, ensure_ascii=False, indent=2)}

## 参考代码骨架（可能不完整）
{json.dumps(code, ensure_ascii=False, indent=2)}"""


IMPL_SYSTEM = """你是一名后端工程师，需要按 PRD 实现「术语一致性校验」模块。

任务：写一个 Python 类 GlossaryChecker，提供以下能力：

1. 构造：接收术语表，每条形如
   {"source_en": "container", "target_zh": "容器", "case_sensitive": false, "do_not_translate": false}

2. check(text: str) -> dict：
   检查一段中文译文中，术语表里的英文词是否被正确翻译。
   返回：
   {
     "total": 术语表词条在原文中出现的总次数,
     "hit": 正确使用标准译法的次数,
     "rate": hit / total（保留 4 位小数）,
     "issues": [
        {"source_en": "容器", "expected": "container", "found": "实际的错误译法", "position": 字符位置}
     ]
   }

3. 必须处理的情况：
   - case_sensitive=false 时不区分大小写匹配
   - do_not_translate=true 的术语应保留英文，不参与校验
   - text 为空时 total=0, rate=0，不能除零报错
   - 同一术语出现多次，每次都要统计

只输出 Python 代码，不要解释，不要 markdown 围栏。代码必须能直接 exec 运行。
"""


TESTS = [
    # (名称, 术语表, 输入文本, 期望的 total, 期望的 rate 范围)
    (
        "全部正确",
        [{"source_en": "container", "target_zh": "容器", "case_sensitive": False, "do_not_translate": False}],
        "把应用放进容器里运行，容器的镜像要更新。",
        2, (1.0, 1.0),
    ),
    (
        "全部错误",
        [{"source_en": "container", "target_zh": "容器", "case_sensitive": False, "do_not_translate": False}],
        "把应用放进集装箱里运行，集装箱的镜像要更新。",
        0, (0.0, 0.0),
    ),
    (
        "大小写不敏感",
        [{"source_en": "API", "target_zh": "接口", "case_sensitive": False, "do_not_translate": False}],
        "调用接口完成操作，再调用接口二次确认。",
        2, (1.0, 1.0),
    ),
    (
        "空文本不能崩",
        [{"source_en": "container", "target_zh": "容器", "case_sensitive": False, "do_not_translate": False}],
        "",
        0, (0.0, 0.0),
    ),
]


async def run_one(model: str, context: str) -> dict:
    orig = llm.model
    llm.model = model
    try:
        raw = await llm.chat_text(
            IMPL_SYSTEM,
            f"以下是 PRD 中与该功能相关的全部信息：\n\n{context}\n\n请实现 GlossaryChecker。",
            temperature=0.1,
            max_tokens=4000,
        )
    finally:
        llm.model = orig

    # 去掉可能的 markdown 围栏
    code = raw.strip()
    if code.startswith("```"):
        lines = code.split("\n")
        code = "\n".join(lines[1:])
        if code.rstrip().endswith("```"):
            code = code.rstrip()[:-3]

    # 语法检查
    import ast
    try:
        ast.parse(code)
        syntax_ok = True
        syntax_err = ""
    except SyntaxError as e:
        syntax_ok = False
        syntax_err = f"{e.msg} (line {e.lineno})"

    if not syntax_ok:
        return {"model": model, "syntax_ok": False, "syntax_err": syntax_err,
                "passed": 0, "total_tests": len(TESTS), "code": code}

    # 实际执行测试
    ns: dict = {}
    try:
        exec(code, ns)  # noqa: S102 - 实验环境，执行模型生成的代码
    except Exception as e:
        return {"model": model, "syntax_ok": True, "load_err": f"{type(e).__name__}: {e}",
                "passed": 0, "total_tests": len(TESTS), "code": code}

    # 找到类
    cls = None
    for k, v in ns.items():
        if isinstance(v, type) and "Check" in k:
            cls = v
            break
    if cls is None:
        return {"model": model, "syntax_ok": True, "load_err": "未找到 GlossaryChecker 类",
                "passed": 0, "total_tests": len(TESTS), "code": code}

    results = []
    passed = 0
    for name, terms, text, exp_total, (lo, hi) in TESTS:
        try:
            inst = cls(terms)
            r = inst.check(text)
            total = r.get("total", -1)
            rate = r.get("rate", -1)
            ok = total == exp_total and lo <= rate <= hi
            if ok:
                passed += 1
            results.append({"test": name, "ok": ok,
                            "got": {"total": total, "rate": rate},
                            "expect": {"total": exp_total, "rate": (lo, hi)}})
        except Exception as e:
            results.append({"test": name, "ok": False,
                            "err": f"{type(e).__name__}: {str(e)[:80]}"})

    return {"model": model, "syntax_ok": True, "passed": passed,
            "total_tests": len(TESTS), "details": results, "code": code}


async def main() -> int:
    prd = load("exp_prd")
    ex = load("exp_exec")
    context = build_context(prd, ex)

    models = [
        "trae/deepseek-v4.1-flash",      # 中等
        "trae/mimo-v2.6-flash",           # 更小
        "trae/minimax-m3.1-flash",        # 小
        "trae/minimax-m2.7",              # 小
    ]

    out = []
    for m in models:
        print(f"\n{'='*64}\n模型: {m}")
        try:
            r = await run_one(m, context)
            out.append(r)
            if not r.get("syntax_ok"):
                print(f"  ❌ 语法错误: {r.get('syntax_err')}")
            elif r.get("load_err"):
                print(f"  ❌ 加载失败: {r.get('load_err')}")
            else:
                print(f"  测试通过: {r['passed']}/{r['total_tests']}")
                for d in r.get("details", []):
                    mark = "✅" if d["ok"] else "❌"
                    print(f"    {mark} {d['test']}: {d.get('got') or d.get('err')}")
        except Exception as e:
            print(f"  FAIL: {type(e).__name__}: {str(e)[:120]}")
            out.append({"model": m, "error": str(e)[:200]})

    # 不保存完整代码到 json（太大），单独存
    with open("data/_exp_impl.json", "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in r.items() if k != "code"} for r in out], f,
                  ensure_ascii=False, indent=2)

    print(f"\n{'='*64}\n汇总：")
    for r in out:
        if r.get("error"):
            print(f"  {r['model']:<38} 失败")
        else:
            print(f"  {r['model']:<38} {r.get('passed', 0)}/{len(TESTS)} 通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
