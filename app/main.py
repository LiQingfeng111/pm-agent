"""FastAPI 服务：REST + SSE 事件流。"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import ROOT, STAGE_LABELS, STAGES, settings
from .engine import Engine, render_blueprint_md, render_exec_md, render_prd_md
from .llm import llm
from .search import bind_store as bind_search_store
from .search import deep_search, health as search_health
from .store_pg import PgStore

app = FastAPI(title="PM Agent · 产品经理智能体", version="2.0.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

store = PgStore(settings.PG_DSN, min_size=settings.PG_POOL_MIN, max_size=settings.PG_POOL_MAX)
bind_search_store(store)
engine = Engine(store)


# ------------------------------------------------------------------ 模型

class CreateProject(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)
    title: str = ""


class TurnRequest(BaseModel):
    text: str = ""
    # auto | gen_prd | gen_blueprint | execute | research
    action: str = "auto"
    # 结构化答案：用户在追问卡上点选或自己填的内容，形如
    # [{"slot": "problem", "values": ["每周10-15场", "自定义补充"]}]
    # 后端直接写回槽位，不再让模型猜归类
    answers: list[dict[str, Any]] = Field(default_factory=list)


class StackUpdate(BaseModel):
    stack: dict[str, str]


class RedirectRequest(BaseModel):
    idea: str = Field(min_length=1, max_length=4000)


@app.put("/api/projects/{pid}/stack")
async def set_stack(pid: str, body: StackUpdate) -> dict:
    p = store.get_project(pid)
    if not p:
        raise HTTPException(404, "项目不存在")
    store.update_project(pid, stack_json=body.stack)
    return {"project": store.get_project(pid)}


@app.post("/api/projects/{pid}/redirect")
async def redirect_project(pid: str, body: RedirectRequest) -> dict:
    """用户确认换方向：清空槽位与产物，从新想法重新澄清。"""
    p = store.get_project(pid)
    if not p:
        raise HTTPException(404, "项目不存在")
    store.update_project(
        pid, idea=body.idea.strip(), title=body.idea.strip()[:28],
        stage="discovery", completeness=0, turn=0,
        prd_json={"title": body.idea.strip()[:28], "_slots": {}},
        blueprint_json={}, exec_json={}, stack_json={},
        memory_json=[],
    )
    store.add_message(pid, "user", "text", {"text": f"（换方向）{body.idea}"},
                      plain=f"（换方向）{body.idea}")
    return {"project": store.get_project(pid)}


# ------------------------------------------------------------------ 基础

@app.get("/api/health")
async def health() -> dict[str, Any]:
    llm_h = await llm.health()
    search_h = await search_health()
    try:
        db_h = store.ping()
        db_h["stats"] = store.cache_stats()
        db_h["vector"] = engine.vectors.status()
    except Exception as e:  # noqa: BLE001
        db_h = {"ok": False, "backend": "postgresql", "error": str(e)[:200]}
    # GitHub 探活是同步 HTTP，放到线程里避免阻塞事件循环
    import asyncio as _aio

    from . import github as _gh

    gh_h = await _aio.to_thread(_gh.health_sync)
    return {
        "ok": llm_h.get("ok", False) and db_h.get("ok", False),
        "llm": llm_h,
        "search": search_h,
        "github": gh_h,
        "db": db_h,
        "model": settings.LLM_MODEL,
        "stages": [{"key": s, "label": STAGE_LABELS[s]} for s in STAGES],
    }


@app.get("/api/architecture")
async def architecture() -> dict:
    """返回架构文档与运行时统计，供前端「架构」页渲染。

    文档来源：docs/ARCHITECTURE.md（由 scripts/gen_flowchart.py 生成）。
    这里同时返回让文档中的数字与实际运行状态一致所需的实时数据，
    避免文档写着 19 条规则、实际已经改了 21 条这种脱节。
    """
    from . import verify as _verify

    doc_path = ROOT / "docs" / "ARCHITECTURE.md"
    try:
        md = doc_path.read_text(encoding="utf-8")
    except OSError:
        md = ""

    # 提取 mermaid 代码块，前端直接渲染，不用自己解析 Markdown
    blocks = re.findall(r"```mermaid\r?\n(.*?)```", md, re.S)

    # 运行时事实
    runtime: dict[str, Any] = {}
    try:
        runtime["vector"] = store.vector_stats()
    except Exception:  # noqa: BLE001
        runtime["vector"] = {"enabled": False}
    try:
        with store.cursor() as cur:
            cur.execute(
                """SELECT
                     (SELECT count(*) FROM projects) AS projects,
                     (SELECT count(*) FROM memories)  AS memories,
                     (SELECT count(*) FROM messages)  AS messages"""
            )
            runtime.update(dict(cur.fetchone() or {}))
    except Exception:  # noqa: BLE001
        pass

    # 规则条数：从代码里数，不写死
    rule_codes = sorted({m for m in re.findall(r'"((?:PRD|CON|EXEC)-\d{3})"', 
                                               (ROOT / "app" / "verify.py").read_text(encoding="utf-8"))})

    return {
        "ok": bool(md),
        "markdown": md,
        "mermaid": blocks,
        "runtime": runtime,
        "rule_count": len(rule_codes),
        "rule_codes": rule_codes,
        "stages": [{"key": s, "label": STAGE_LABELS[s]} for s in STAGES],
    }


@app.get("/api/stats")
async def stats() -> dict:
    """首页概览：项目数、产物数、向量库规模，用于空状态工作台。"""
    try:
        with store.cursor() as cur:
            cur.execute(
                """SELECT
                     (SELECT count(*) FROM projects)                              AS projects,
                     (SELECT count(*) FROM projects WHERE stage = 'done')         AS delivered,
                     (SELECT count(*) FROM messages)                              AS messages,
                     (SELECT count(*) FROM versions)                              AS versions,
                     (SELECT count(*) FROM memories)                              AS memories,
                     (SELECT count(*) FROM search_cache)                          AS search_entries,
                     (SELECT COALESCE(sum(hit_count), 0) FROM search_cache)       AS search_reuse"""
            )
            row = dict(cur.fetchone() or {})
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}
    vec = store.vector_stats() if store.vector_enabled else {"enabled": False}
    row.update({"ok": True, "vector": vec})
    return row


@app.get("/api/search/semantic")
async def semantic_search(q: str = Query(min_length=1), limit: int = 8) -> dict:
    """语义检索：同时查记忆与历史抓取结果（pgvector）。"""
    memories = await engine.vectors.search_memories(q, limit=limit)
    hits = await engine.vectors.search_hits(q, limit=limit)
    return {
        "keyword": q,
        "ready": engine.vectors.ready(),
        "memories": memories,
        "hits": hits,
    }


_reindex_lock = asyncio.Lock()


@app.post("/api/vectors/reindex")
async def reindex_vectors(project_id: str = "") -> dict:
    """给记忆与检索结果补向量。

    project_id 为空 = 重建全部项目。
    必须在服务进程内跑：embedding 模型常驻内存，另起进程会重复占用 ~2GB 且易崩。
    同一时刻只允许一个重建任务（torch 推理串行，并发无意义且耗内存）。
    """
    if _reindex_lock.locked():
        return {"ok": False, "reason": "已有重建任务在跑，请稍后"}

    async with _reindex_lock:
        with store.cursor() as cur:
            cur.execute("SELECT id FROM projects ORDER BY created_at")
            all_ids = [r["id"] for r in cur.fetchall()]

        targets = [project_id] if project_id else all_ids
        total_mem = 0
        detail: list[dict] = []
        for pid in targets:
            n = await engine.vectors.index_project_memories(pid)
            total_mem += n
            detail.append({"project": pid, "memories": n})

        hits = await engine.vectors.index_search_results(since_minutes=60 * 24 * 60)

        # 话题基线必须用新模型重算：旧基线是上一个模型空间的向量，与当前不可比
        rebased = 0
        for pid in targets:
            p = store.get_project(pid)
            if not p:
                continue
            base = f"{p['title']}。{p['idea']}"[:500]
            await engine.vectors.update_topic(pid, base)
            rebased += 1

        return {
            "ok": True,
            "projects": len(targets),
            "memories": total_mem,
            "hits": hits,
            "rebased": rebased,
            "detail": detail,
            "stats": store.vector_stats(),
        }


@app.get("/api/search/history")
async def search_history(q: str = Query(min_length=1), limit: int = 10) -> dict:
    """从 PostgreSQL 里检索历史抓取结果（按标题/正文相关度）。"""
    return {"keyword": q, "hits": store.search_hits(q, limit)}


@app.get("/api/memories")
async def search_memories(q: str = Query(min_length=1), limit: int = 20) -> dict:
    """跨项目检索长期记忆。"""
    return {"keyword": q, "memories": store.search_memories(q, limit)}


@app.get("/api/projects")
async def list_projects() -> dict:
    return {"projects": store.list_projects()}


@app.post("/api/projects")
async def create_project(body: CreateProject) -> dict:
    p = store.create_project(body.idea, body.title)
    store.add_message(p["id"], "user", "text", {"text": body.idea}, plain=body.idea)
    return {"project": p}


@app.get("/api/projects/{pid}")
async def get_project(pid: str) -> dict:
    p = store.get_project(pid)
    if not p:
        raise HTTPException(404, "项目不存在")
    return {
        "project": p,
        "messages": store.list_messages(pid),
        "versions": {
            "prd": store.list_versions(pid, "prd"),
            "blueprint": store.list_versions(pid, "blueprint"),
            "exec": store.list_versions(pid, "exec"),
        },
    }


@app.delete("/api/projects/{pid}")
async def delete_project(pid: str) -> dict:
    store.delete_project(pid)
    return {"ok": True}


@app.put("/api/projects/{pid}/stack")
async def set_stack(pid: str, body: StackUpdate) -> dict:
    p = store.get_project(pid)
    if not p:
        raise HTTPException(404, "项目不存在")
    store.update_project(pid, stack_json=body.stack)
    return {"project": store.get_project(pid)}


@app.get("/api/projects/{pid}/version/{kind}/{version}")
async def get_version(pid: str, kind: str, version: int) -> dict:
    v = store.get_version(pid, kind, version)
    if not v:
        raise HTTPException(404, "版本不存在")
    return {"version": v}


# ------------------------------------------------------------------ 对话（SSE）

@app.post("/api/projects/{pid}/turn")
async def turn(pid: str, body: TurnRequest, request: Request) -> StreamingResponse:
    if not store.get_project(pid):
        raise HTTPException(404, "项目不存在")

    async def gen():
        try:
            async for ev in engine.turn(pid, body.text, body.action, body.answers):
                if await request.is_disconnected():
                    break
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:  # noqa: BLE001
            payload = {"type": "error", "text": f"内部错误：{type(e).__name__}: {e}"}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield 'data: {"type":"end"}\n\n'

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ------------------------------------------------------------------ 检索

@app.get("/api/search")
async def search_api(q: str = Query(min_length=1), k: int = 5) -> dict:
    data = await deep_search([q], k, read_pages=1)
    return data


# ------------------------------------------------------------------ 导出

@app.get("/api/projects/{pid}/export/{kind}")
async def export_doc(pid: str, kind: str) -> JSONResponse:
    p = store.get_project(pid)
    if not p:
        raise HTTPException(404, "项目不存在")
    if kind == "prd":
        md = render_prd_md({k: v for k, v in (p.get("prd") or {}).items() if not k.startswith("_")})
    elif kind == "blueprint":
        md = render_blueprint_md(
            {k: v for k, v in (p.get("blueprint") or {}).items() if not k.startswith("_")},
            p.get("stack") or {},
        )
    elif kind == "exec":
        md = render_exec_md(p.get("exec") or {})
    else:
        raise HTTPException(400, "kind 只能是 prd / blueprint / exec")
    return JSONResponse({"filename": f"{pid}-{kind}.md", "content": md})


@app.get("/api/projects/{pid}/files")
async def list_files(pid: str) -> dict:
    d = settings.WORKSPACE / pid
    if not d.exists():
        return {"files": []}
    files = [
        {"name": f.name, "size": f.stat().st_size}
        for f in sorted(d.iterdir()) if f.is_file()
    ]
    return {"files": files}


@app.get("/api/projects/{pid}/files/{name}")
async def read_file(pid: str, name: str) -> dict:
    d = settings.WORKSPACE / pid
    f = d / name
    if not f.exists() or not f.is_file() or f.parent.resolve() != d.resolve():
        raise HTTPException(404, "文件不存在")
    return {"name": name, "content": f.read_text(encoding="utf-8", errors="replace")}


# ------------------------------------------------------------------ 静态

if settings.WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(settings.WEB_DIR), html=True), name="web")


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.HOST, port=settings.PORT, log_level="info")


if __name__ == "__main__":
    main()
