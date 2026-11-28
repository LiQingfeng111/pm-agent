"""全量调用轨迹记录：把每次模型调用、审查、检索的输入输出都记下来。

用途：审查 Agent 到底做了什么、每步喂了什么给模型、模型回了什么。

设计原则：
1. **默认关闭**，只在环境变量 TRACE=1 时开启，避免平时写盘影响性能
2. **只记录不修改**，所有记录点都是旁路，不改业务逻辑
3. 记录到 data/trace/<project_id>.jsonl，一行一个事件，方便 jq / pandas 处理
4. 敏感信息（API key）不落盘

用法：
    PM_TRACE=1 python -m uvicorn app.main:app ...
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .config import ROOT

TRACE_DIR = ROOT / "data" / "trace"
_ENABLED = os.getenv("PM_TRACE", "").strip() in ("1", "true", "True", "yes")


def enabled() -> bool:
    return _ENABLED


def _clip(v: Any, n: int) -> Any:
    """截断长文本，但保留结构。

    注意 n 要足够大：审查轨迹时最需要的就是看模型完整输出，
    截到 4000 字会导致看不到 JSON 结尾，无法判断输出是否合法。
    实测 PRD 输出有 6000+ 字，截断后完全看不出结构对不对。
    """
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + f"…[+{len(v)-n}字]"
    if isinstance(v, list):
        return [_clip(x, n) for x in v]
    if isinstance(v, dict):
        return {k: _clip(x, n) for k, x in v.items()}
    return v


# 单个字段的最大记录长度。够放下完整 prompt 和模型输出，
# 又不会让轨迹文件大到无法打开。
MAX_FIELD = 20000


class Tracer:
    """一次完整调用的轨迹写入器。

    注意：多个 turn 会共用同一个文件（同一项目的完整流程），
    所以**不能**在构造时清空 —— 之前那样做导致 7 轮只剩最后一轮的记录。
    改为：文件不存在时创建，已存在则追加。
    """

    def __init__(self, project_id: str) -> None:
        self.pid = project_id
        self.t0 = time.time()
        self.step = 0
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        self.path = TRACE_DIR / f"{project_id}.jsonl"
        # 只在文件不存在时创建；存在就追加（多轮同一项目）
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def write(self, kind: str, **fields: Any) -> None:
        if not _ENABLED:
            return
        self.step += 1
        rec = {
            "seq": self.step,
            "t": round(time.time() - self.t0, 3),
            "kind": kind,
            **{k: _clip(v, MAX_FIELD) for k, v in fields.items()},
        }
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass


# 当前活跃的 tracer（单用户本地工具，用全局变量足够）
_current: Tracer | None = None
_created: set[str] = set()


def start(project_id: str) -> Tracer:
    """开始一轮记录。同一项目复用同一个 Tracer 实例。"""
    global _current
    if _current is None or _current.pid != project_id:
        _current = Tracer(project_id)
    return _current


def get() -> Tracer | None:
    return _current


def stop() -> None:
    global _current
    _current = None
