"""向量化：本地 embedding 模型（transformers + torch），失败自动降级为关键词检索。

为什么不用 API：
本项目所用的模型网关只提供 chat 接口，没有 /v1/embeddings（实测多种模型名均 404），
而 pgvector 需要向量来源，所以向量在本地算。

为什么不用 sentence-transformers：
它强依赖 datasets，而本机 huggingface_hub / datasets 版本互相打架，
只为了 encode 一句文本不值得动整条依赖链。这里直接用 transformers 的
AutoModel + CLS 池化 + L2 归一化，等价于 bge 官方的用法。

选型：中文为主 → BAAI/bge-small-zh-v1.5（512 维、95MB、CPU 单条约 10-20ms）。
换模型时必须同时换库里的向量，否则向量空间不兼容；模型名与维度会一起记录。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import threading
from typing import Iterable

from .config import settings

# 国内可直连的镜像（huggingface.co 在本机不可达）
os.environ.setdefault("HF_ENDPOINT", settings.EMBED_HF_ENDPOINT)
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# 单批编码条数：bge-m3 1024 维，一次 32 条峰值内存可控
ENCODE_BATCH = 32

_lock = threading.Lock()
_infer_lock = threading.Lock()   # torch 推理必须串行：c10.dll 非线程安全，并发会 0xc0000005
_tok = None
_mdl = None
_dim = 0
_failed_for = ""


def _load():
    """按需加载（首次含下载，之后常驻内存）。"""
    global _tok, _mdl, _dim, _failed_for

    # 配置里留空 = 用户主动关闭语义检索，不应尝试加载模型
    if not settings.EMBED_ENABLED:
        return None, None

    name = settings.EMBED_MODEL
    if _mdl is not None and _failed_for != name:
        return _tok, _mdl
    if _failed_for == name:
        return None, None

    with _lock:
        if _mdl is not None and _failed_for != name:
            return _tok, _mdl
        if _failed_for == name:
            return None, None
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer

            torch.set_grad_enabled(False)
            # 内部并行会与外部线程争抢，反而更容易崩；单线程足够（句子短）
            torch.set_num_threads(1)
            torch.set_num_interop_threads(1) if torch.get_num_interop_threads() > 1 else None

            tok = AutoTokenizer.from_pretrained(name)
            mdl = AutoModel.from_pretrained(name)
            mdl.eval()

            device = settings.EMBED_DEVICE
            if device == "cuda" and torch.cuda.is_available():
                mdl = mdl.to("cuda")
            else:
                device = "cpu"

            _tok, _mdl = tok, mdl
            _dim = int(mdl.config.hidden_size)
            _failed_for = ""
            print(f"[embed] 已加载 {name}（dim={_dim}, device={device}）")
            return _tok, _mdl
        except Exception as e:  # noqa: BLE001
            _failed_for = name
            print(f"[embed] 模型加载失败，检索退回关键词模式：{type(e).__name__}: {e}")
            return None, None


def dim() -> int:
    _load()
    return _dim


def available() -> bool:
    tok, mdl = _load()
    return tok is not None and mdl is not None


def _encode_sync(texts: list[str]) -> list[list[float]]:
    import torch

    tok, mdl = _load()
    if tok is None or mdl is None:
        raise RuntimeError("embedding 模型不可用")

    # 关键：torch 的 C++ 内核（c10.dll）不是线程安全的，
    # asyncio.to_thread 会让多个请求并发进入推理，实测直接段错误崩溃。
    # 这里强制串行；单句只需几十毫秒，串行的代价远小于崩进程。
    with _infer_lock:
        batch = tok(
            texts, padding=True, truncation=True, max_length=512, return_tensors="pt"
        )
        if settings.EMBED_DEVICE == "cuda" and torch.cuda.is_available():
            batch = {k: v.to("cuda") for k, v in batch.items()}

        with torch.no_grad():
            out = mdl(**batch)
        # bge 系列用 [CLS] 向量作为句向量
        vec = out.last_hidden_state[:, 0]
        # L2 归一化 → 余弦距离 = 1 - 内积，值域稳定
        vec = torch.nn.functional.normalize(vec, p=2, dim=1)
        result = vec.cpu().tolist()

    del batch, out, vec
    return result


async def embed(texts: Iterable[str]) -> list[list[float]] | None:
    """批量向量化；模型不可用返回 None，调用方据此降级。

    分批处理：bge-m3 是 1024 维、单批过大时峰值内存很高（本机 15.7GB 紧张），
    分批既能控内存，也让锁持有时间更短。
    """
    items = [t for t in texts if isinstance(t, str) and t.strip()]
    if not items:
        return []

    out: list[list[float]] = []
    try:
        for i in range(0, len(items), ENCODE_BATCH):
            chunk = items[i : i + ENCODE_BATCH]
            vecs = await asyncio.to_thread(_encode_sync, chunk)
            out.extend(vecs)
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[embed] 向量化失败：{type(e).__name__}: {e}")
        return None


def embed_sync(texts: list[str]) -> list[list[float]] | None:
    """同步版，给启动预热/脚本用。"""
    try:
        return _encode_sync(texts)
    except Exception as e:  # noqa: BLE001
        print(f"[embed] 向量化失败：{type(e).__name__}: {e}")
        return None


def cache_key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def status() -> dict:
    if not settings.EMBED_ENABLED:
        return {
            "ok": False,
            "model": "",
            "disabled": True,
            "error": "语义检索已关闭（PM_EMBED_MODEL 留空），当前使用关键词检索",
        }
    ok = available()
    if not ok:
        return {
            "ok": False,
            "model": settings.EMBED_MODEL,
            "error": f"模型不可用（{settings.EMBED_MODEL}），检索退回关键词模式",
        }
    return {"ok": True, "model": settings.EMBED_MODEL, "dim": dim(),
            "device": settings.EMBED_DEVICE}
