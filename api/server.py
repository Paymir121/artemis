"""
FastAPI server for Artemis agent.
All agent events flow through py_logger → WebLogHandler → push_log → /ws/logs.
"""

import asyncio
import dataclasses
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agent.runner import run_agent
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import STEP_START, STEP_DONE, TOOL_RESULT, TOOL_CALL, EXEC_STEP_FAILED, SESSION_END
from llm.client import list_models, get_model_info
from logger.logger import py_logger, WS_CLIENTS, LOG_BUFFER

_HERE       = Path(__file__).resolve().parent
_STATIC_DIR = _HERE.parent / "static"
_config_mgr = ConfigManager()

app = FastAPI(title="Artemis", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# ── Runtime state ──────────────────────────────────────────────────────────

_run_lock = asyncio.Lock()

_run_state: dict[str, Any] = {
    "status":        "idle",   # idle | running | succeeded | failed
    "task":          None,
    "project_root":  None,
    "model":         None,
    "started_at":    None,
    "finished_at":   None,
    "steps":         [],
    "summary":       None,     # final summary text from LLM
    "files_written": [],       # files actually written
}


# ── Pages ──────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return FileResponse(_STATIC_DIR / "index.html", media_type="text/html")


@app.get("/settings")
async def settings_page():
    return FileResponse(_STATIC_DIR / "settings.html", media_type="text/html")


# ── Config API ─────────────────────────────────────────────────────────────

@app.get("/config")
async def get_config():
    return JSONResponse(_config_mgr.read_raw())


@app.put("/config")
async def put_config(body: dict):
    if _run_state["status"] == "running":
        raise HTTPException(409, "Cannot modify config during an active run")
    try:
        _config_mgr.write_raw(body)
    except ValueError as e:
        raise HTTPException(422, str(e))
    py_logger.info("Config updated via API")
    return {"ok": True}


@app.post("/save_settings")
async def save_settings(body: dict):
    """
    Patch a single config section.
    Body: {"section": "llm"|"context"|"agent"|"api", "data": {field: value, ...}}
    """
    if _run_state["status"] == "running":
        raise HTTPException(409, "Cannot modify config during an active run")

    section = (body.get("section") or "").strip()
    data    = body.get("data") or {}

    valid_sections = {"llm", "context", "agent", "api", "prompts", "routing", "mcp"}
    if section not in valid_sections:
        raise HTTPException(400, f"Unknown section: {section!r}. Valid: {valid_sections}")
    if not isinstance(data, dict):
        raise HTTPException(400, "data must be an object")

    current = _config_mgr.read_raw()
    current.setdefault(section, {}).update(data)

    try:
        _config_mgr.write_raw(current)
    except ValueError as e:
        raise HTTPException(422, str(e))

    py_logger.info(f"Settings saved: section={section!r} keys={list(data.keys())}")
    return {"ok": True, "message": f"Раздел «{section}» сохранён"}


# ── Models API ─────────────────────────────────────────────────────────────

@app.get("/api/models")
async def get_models():
    """Return list of models available in LM Studio with rich info."""
    loop = asyncio.get_event_loop()
    cfg    = _config_mgr.load_snapshot()
    models = await loop.run_in_executor(None, list_models, cfg.base_url)

    # Enrich with native API info where available
    async def _info(m_id: str):
        info = await loop.run_in_executor(None, get_model_info, m_id, cfg.base_url)
        if info:
            return {
                "id":                   info.id,
                "architecture":         info.architecture,
                "quantization":         info.quantization,
                "parameter_count":      info.parameter_count,
                "format":               info.format,
                "max_context_length":   info.max_context_length,
                "loaded_context_length": info.loaded_context_length,
                "capabilities":         info.capabilities,
            }
        return {"id": m_id}

    import asyncio as _aio
    details = await _aio.gather(*[_info(m) for m in models])
    return {"models": models, "default": cfg.model, "details": details}


# ── Run API ────────────────────────────────────────────────────────────────

@app.get("/status")
async def get_status():
    return {
        "status":        _run_state["status"],
        "task":          _run_state["task"],
        "project_root":  _run_state["project_root"],
        "model":         _run_state["model"],
        "started_at":    _run_state["started_at"],
        "finished_at":   _run_state["finished_at"],
        "summary":       _run_state["summary"],
        "files_written": _run_state["files_written"],
    }


@app.post("/run", status_code=202)
async def post_run(body: dict):
    task = (body.get("task") or "").strip()
    if not task:
        raise HTTPException(400, "task is required")

    if _run_state["status"] == "running":
        raise HTTPException(409, "An agent run is already in progress")

    cfg = _config_mgr.load_snapshot()

    project_root_str = (body.get("project_root") or "").strip()
    if project_root_str:
        root = Path(project_root_str).expanduser().resolve()
    elif cfg.work_dir:
        root = Path(cfg.work_dir).expanduser().resolve()
    else:
        root = _HERE.parent
    if not root.is_dir():
        raise HTTPException(400, f"project_root not found: {root}")

    # Allow per-run model override from UI
    model_override = (body.get("model") or "").strip()
    if model_override:
        cfg = dataclasses.replace(cfg, model=model_override)

    # Allow per-run routing mode override from UI
    routing_override = (body.get("routing_mode") or "").strip()
    if routing_override:
        cfg = dataclasses.replace(cfg, routing_mode=routing_override)

    loop = asyncio.get_event_loop()

    _run_state.update({
        "status":        "running",
        "task":          task,
        "project_root":  str(root),
        "model":         cfg.model,
        "started_at":    datetime.now(timezone.utc).isoformat(),
        "finished_at":   None,
        "steps":         [],
        "summary":       None,
        "files_written": [],
    })

    py_logger.info(
        f"RUN START — task={task!r}  root={root}  "
        f"model={cfg.model}  thinking={'on' if cfg.enable_thinking else 'off'}"
    )

    _LOG_TRUNCATE_KINDS = {TOOL_RESULT, TOOL_CALL}
    _LOG_MAX_CONTENT    = 200

    def _on_event(event) -> None:
        if event.kind in _LOG_TRUNCATE_KINDS:
            data = dict(event.data)
            content = str(data.get("content", ""))
            if len(content) > _LOG_MAX_CONTENT:
                data["content"] = content[:_LOG_MAX_CONTENT] + f"… [{len(content) - _LOG_MAX_CONTENT} chars]"
            py_logger.info(f"[{event.kind}] {data}")
        else:
            py_logger.info(f"[{event.kind}] {event.data}")
        if event.kind == STEP_START:
            d = event.data
            _run_state["steps"].append({
                "index":  d["index"],
                "action": d["action"],
                "path":   d["path"],
                "status": "running",
                "result": "",
            })
        elif event.kind == STEP_DONE:
            d = event.data
            for s in _run_state["steps"]:
                if s["index"] == d["index"]:
                    s["status"] = d["status"]
                    break
        elif event.kind == EXEC_STEP_FAILED:
            d = event.data
            reason = str(d.get("reason", ""))
            if len(reason) > 300:
                reason = reason[:300] + "…"
            for s in _run_state["steps"]:
                if s["action"] == d.get("action") and s["path"] == d.get("path"):
                    s["result"] = reason
                    break
        elif event.kind == SESSION_END:
            d = event.data
            _run_state["summary"]       = d.get("summary", "")
            _run_state["files_written"] = d.get("files_written", [])

    bus = EventBus(on_post=_on_event)

    async def _run() -> None:
        async with _run_lock:
            success = await loop.run_in_executor(None, run_agent, task, root, cfg, bus)
            _run_state["status"]      = "succeeded" if success else "failed"
            _run_state["finished_at"] = datetime.now(timezone.utc).isoformat()
            if success:
                py_logger.success("RUN COMPLETE — succeeded")
            else:
                py_logger.error("RUN COMPLETE — failed")

    asyncio.create_task(_run())

    return {"status": "running", "task": task, "root": str(root), "model": cfg.model}


@app.get("/steps")
async def get_steps():
    return {"steps": _run_state["steps"]}


@app.post("/clear_logs")
async def clear_logs():
    LOG_BUFFER.clear()
    return {"ok": True}


# ── WebSocket ──────────────────────────────────────────────────────────────

@app.websocket("/ws/logs")
async def ws_logs(ws: WebSocket) -> None:
    await ws.accept()
    WS_CLIENTS.add(ws)
    for line in list(LOG_BUFFER):
        try:
            await ws.send_text(line)
        except Exception:
            break
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        WS_CLIENTS.discard(ws)
