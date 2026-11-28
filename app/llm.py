"""OpenAI 兼容 LLM 客户端：强约束 JSON 输出 + 解析修复 + 模型回退。"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx

from .config import settings


class LLMError(RuntimeError):
    pass


# 推理型模型的最小 JSON 输出预算：低于这个值，推理阶段就会把预算耗尽，正文变空。
MIN_JSON_TOKENS = 1200


_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


def _balanced(text: str, start: int) -> str | None:
    """从 text[start] 处的 { 或 [ 起，找到配平的结尾（跳过字符串内括号）。"""
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _strip_trailing_commas(s: str) -> str:
    return re.sub(r",(\s*[}\]])", r"\1", s)


def _repair_truncated(s: str) -> str | None:
    """把被 max_tokens 截断的 JSON 补全：闭合字符串与未结束的括号。"""
    if not s or s[0] not in "{[":
        return None
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack and stack[-1] == ch:
                stack.pop()
            else:
                return None
    if not stack:
        return s if not in_str else None

    out = s
    if in_str:
        # 去掉可能悬空的转义符再闭合字符串
        if out.endswith("\\"):
            out = out[:-1]
        out += '"'
    out = re.sub(r",\s*$", "", out.rstrip())
    out = out.rstrip()
    for closer in reversed(stack):
        out += closer
    return out


def _top_level_spans(text: str) -> list[str]:
    """找出所有顶层（深度 0）的平衡 {...} 或 [...] 片段。"""
    spans: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] not in "{[":
            i += 1
            continue
        chunk = _balanced(text, i)
        if chunk:
            spans.append(chunk)
            i += len(chunk)
        else:
            # 从 i 到结尾都是未闭合的：尝试修复
            fixed = _repair_truncated(text[i:])
            if fixed:
                spans.append(fixed)
            break
    return spans


def extract_json(text: str, expect: str = "object") -> Any:
    """从任意模型输出里抠出 JSON。只接受顶层对象/数组，绝不返回嵌套片段。"""
    if not text or not text.strip():
        raise LLMError("模型返回为空")

    def accept(obj: Any) -> Any:
        if expect == "object":
            if isinstance(obj, dict):
                return obj
            raise LLMError("期望 JSON 对象，实际是数组")
        return obj

    candidates: list[str] = [m.group(1).strip() for m in _FENCE.finditer(text)]
    candidates.append(text.strip())

    for cand in candidates:
        if not cand:
            continue
        for attempt in (cand, _strip_trailing_commas(cand)):
            try:
                return accept(json.loads(attempt))
            except json.JSONDecodeError:
                continue
        for span in _top_level_spans(cand):
            for attempt in (span, _strip_trailing_commas(span)):
                try:
                    return accept(json.loads(attempt))
                except json.JSONDecodeError:
                    continue

    preview = text[:300].replace("\n", " ")
    tail = text[-160:].replace("\n", " ")
    raise LLMError(f"模型输出无法解析为 JSON（首部：{preview} … 尾部：{tail}）")



class LLMClient:
    def __init__(self) -> None:
        self.base_url = settings.LLM_BASE_URL
        self.api_key = settings.LLM_API_KEY
        self.model = settings.LLM_MODEL
        self.fallback = settings.LLM_FALLBACK_MODEL
        self.timeout = settings.LLM_TIMEOUT
        self._sem = asyncio.Semaphore(4)

    # ---------- 底层请求 ----------

    async def _raw(
        self,
        model: str,
        messages: list[dict],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = True,
    ) -> tuple[str, str]:
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": settings.LLM_TEMPERATURE if temperature is None else temperature,
            "max_tokens": max_tokens or settings.LLM_MAX_TOKENS,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            try:
                r = await client.post(url, headers=headers, json=body)
            except httpx.HTTPError as e:
                raise LLMError(f"连接模型网关失败：{e}") from e
            if r.status_code != 200:
                snippet = r.text[:300]
                if json_mode and r.status_code in (400, 422):
                    # 部分网关不支持 response_format，降级重试一次
                    return await self._raw(
                        model, messages, temperature=temperature,
                        max_tokens=max_tokens, json_mode=False,
                    )
                raise LLMError(f"模型网关返回 {r.status_code}：{snippet}")
            try:
                data = r.json()
            except json.JSONDecodeError as e:
                raise LLMError("模型网关返回非 JSON 响应") from e

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"模型无返回：{str(data)[:300]}")
        choice = choices[0]
        msg = choice.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):  # 某些网关返回分段
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not content:
            raise LLMError("模型返回内容为空")
        return content, str(choice.get("finish_reason") or "")

    # ---------- 对外接口 ----------

    async def chat_json(
        self,
        system: str,
        user: str,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        retries: int = 2,
        expect: str = "object",
        purpose: str = "",
    ) -> dict:
        models = [self.model]
        if self.fallback and self.fallback != self.model:
            models.append(self.fallback)

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        last_err: Exception | None = None
        total = len(models) * (retries + 1)
        # 推理型模型会先消耗 reasoning token，预算太小会导致正文为空，
        # 所以设一个下限，避免调用方传 400 这类小值被推理吃光。
        token_budget = max(max_tokens or settings.LLM_MAX_TOKENS, MIN_JSON_TOKENS)

        # 轨迹埋点（只在 PM_TRACE=1 时生效）
        from . import trace as _trace

        tr = _trace.get()

        async with self._sem:
            for attempt in range(total):
                model = models[min(attempt // (retries + 1), len(models) - 1)]
                msgs = list(messages)
                if attempt > 0:
                    msgs.append({
                        "role": "user",
                        "content": (
                            "上一次输出不完整或格式不对。请严格只输出一个完整合法的 JSON 对象，"
                            "不要任何 markdown 围栏或说明文字，字段宁可精简也要保证 JSON 闭合完整。"
                        ),
                    })
                t_start = time.time()
                try:
                    raw, finish = await self._raw(
                        model, msgs, temperature=temperature,
                        max_tokens=token_budget, json_mode=True,
                    )
                    if tr:
                        tr.write(
                            "llm",
                            purpose=purpose or "未标注",
                            model=model,
                            attempt=attempt + 1,
                            temperature=(settings.LLM_TEMPERATURE
                                         if temperature is None else temperature),
                            max_tokens=token_budget,
                            system=system,
                            user=user,
                            output=raw,
                            finish_reason=finish,
                            ms=int((time.time() - t_start) * 1000),
                        )
                    if finish == "length":
                        token_budget = min(token_budget * 2, 16000)
                        raise LLMError("输出被 max_tokens 截断")
                    data = extract_json(raw, expect=expect)
                    if isinstance(data, dict):
                        return data
                    return {"items": data}
                except LLMError as e:
                    last_err = e
                    if tr:
                        tr.write("llm_error", purpose=purpose or "未标注",
                                 model=model, attempt=attempt + 1, error=str(e))
                    await asyncio.sleep(0.5 * (attempt + 1))
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    if tr:
                        tr.write("llm_error", purpose=purpose or "未标注",
                                 model=model, attempt=attempt + 1, error=str(e))
                    await asyncio.sleep(0.5 * (attempt + 1))
        raise LLMError(f"模型调用失败：{last_err}")

    async def chat_text(
        self, system: str, user: str, *, temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        async with self._sem:
            content, _ = await self._raw(
                self.model,
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=temperature, max_tokens=max_tokens, json_mode=False,
            )
            return content

    async def health(self) -> dict:
        try:
            # 该网关是推理型模型，token 预算过小时推理阶段就耗尽预算、正文为空，
            # 所以探活也要给足余量。
            raw, _ = await asyncio.wait_for(
                self._raw(
                    self.model,
                    [{"role": "user", "content": '只回复 JSON：{"ok":true}'}],
                    max_tokens=300,
                ),
                timeout=60,
            )
            return {"ok": bool(raw.strip()), "model": self.model, "sample": raw[:80]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "model": self.model, "error": str(e)[:300]}



llm = LLMClient()
