"""
FastAPI server for Artemis agent.
All agent events flow through py_logger → WebLogHandler → push_log → /ws/logs.
"""

import asyncio
import json
import logging
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api.battle import router as battle_router
from api.browse import BrowseUnavailable, pick_directory
from api.http import load_snapshot_or_500, require_idle, write_raw_or_422
from core.project_root import resolve_project_root
from api.run_service import (
    PENDING_PERMISSIONS, PERMISSION_DECISIONS, format_approval_subject, start_run,
)
from api.state import CurrentRun
from config.manager import ConfigError, ConfigManager
from llm.client import list_models, get_model_info, benchmark_generation, LLMError
from logger.broadcast import fanout_text, set_main_loop
from logger.logger import py_logger, WS_CLIENTS, LOG_BUFFER
from sessions.db import DEFAULT_DB_PATH
from sessions.manager import (
    InvalidSessionId, SessionNotFound, SessionStore, normalize_project_root,
)

_HERE = Path(__file__).resolve().parent
_STATIC_DIR = _HERE.parent / "static"
_config_mgr = ConfigManager()
_session_store = SessionStore(db_path=DEFAULT_DB_PATH)
_current_run = CurrentRun()

_run_lock = asyncio.Lock()
_bench_lock = asyncio.Lock()
_run_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="artemis-run")
_browse_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="artemis-browse")

_EVENT_WS_CLIENTS: set[WebSocket] = set()
EVENT_BUFFER: deque[str] = deque(maxlen=500)


class _UvicornWsNoiseFilter(logging.Filter):
    """Drop uvicorn's WebSocket handshake INFO lines (accepted / open / closed)."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if msg.startswith("connection open") or msg.startswith("connection closed"):
            return False
        if '"WebSocket ' in msg and "[accepted]" in msg:
            return False
        return True


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Capture the loop that's actually serving requests, so worker threads
    # (run_agent runs in run_in_executor) can hand events back to it via
    # asyncio.run_coroutine_threadsafe() instead of the thread-local
    # asyncio.get_running_loop().
    set_main_loop(asyncio.get_running_loop())
    log = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, _UvicornWsNoiseFilter) for f in log.filters):
        log.addFilter(_UvicornWsNoiseFilter())
    yield


app = FastAPI(title="Artemis", docs_url=None, redoc_url=None, lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
app.include_router(battle_router)


def _broadcast_event(kind: str, data: dict, timestamp: str, session_id: str | None = None) -> None:
    """Buffer + fan out one event as JSON to every connected /ws/events client.

    Safe to call from a worker thread (see logger/broadcast.py) — always
    buffers first, so late-connecting clients still get replay even if this
    fires before the main loop was captured or before any client connected.
    """
    payload = {"kind": kind, "data": data, "timestamp": timestamp}
    if session_id is not None:
        payload["session_id"] = session_id
    line = json.dumps(payload, ensure_ascii=False, default=str)
    EVENT_BUFFER.append(line)
    fanout_text(_EVENT_WS_CLIENTS, line)


@app.get("/")
async def root():
    return FileResponse(_STATIC_DIR / "index.html", media_type="text/html")


@app.get("/settings")
async def settings_page():
    return FileResponse(_STATIC_DIR / "settings.html", media_type="text/html")


@app.get("/config")
async def get_config():
    return JSONResponse(_config_mgr.read_raw())


@app.put("/config")
async def put_config(body: dict):
    require_idle(_current_run, "Cannot modify config during an active run")
    write_raw_or_422(_config_mgr, body)
    py_logger.info("Config updated via API")
    return {"ok": True}


@app.post("/save_settings")
async def save_settings(body: dict):
    require_idle(_current_run, "Cannot modify config during an active run")

    section = (body.get("section") or "").strip()
    data = body.get("data") or {}

    valid_sections = {
        "llm", "context", "agent", "api", "prompts", "routing", "mcp",
        "context_layers", "permissions",
    }
    if section not in valid_sections:
        raise HTTPException(400, f"Unknown section: {section!r}. Valid: {valid_sections}")
    if not isinstance(data, dict):
        raise HTTPException(400, "data must be an object")

    current = _config_mgr.read_raw()
    current.setdefault(section, {}).update(data)
    write_raw_or_422(_config_mgr, current)

    py_logger.info(f"Settings saved: section={section!r} keys={list(data.keys())}")
    return {"ok": True, "message": f"Раздел «{section}» сохранён"}


@app.post("/context_layers/rescan")
async def rescan_context_layers():
    """Copy any missing ~/.artemis template files. Does not import Cursor/Claude
    paths and does not rewrite context_layers.import."""
    require_idle(_current_run, "Cannot rescan during an active run")

    from agent.context_layers import global_profile_dir, vault_root
    from agent.env_detect import seed_user_profile
    copied = seed_user_profile()
    profile = global_profile_dir()
    try:
        cfg = _config_mgr.load_snapshot()
        vault = vault_root(cfg)
    except ConfigError:
        vault = profile / "vault"
    result = {
        "copied": copied,
        "profile": str(profile),
        "vault": str(vault),
    }
    py_logger.info(f"Artemis profile reseeded: copied={copied}")
    return {"ok": True, "detected": result}


@app.get("/api/models")
async def get_models():
    """Return list of models available in LM Studio with rich info."""
    loop = asyncio.get_running_loop()
    cfg = load_snapshot_or_500(_config_mgr)
    models = await loop.run_in_executor(None, list_models, cfg.base_url)

    async def _info(m_id: str):
        info = await loop.run_in_executor(None, get_model_info, m_id, cfg.base_url)
        if info:
            return {
                "id": info.id,
                "architecture": info.architecture,
                "quantization": info.quantization,
                "parameter_count": info.parameter_count,
                "format": info.format,
                "max_context_length": info.max_context_length,
                "loaded_context_length": info.loaded_context_length,
                "capabilities": info.capabilities,
            }
        return {"id": m_id}

    details = await asyncio.gather(*[_info(m) for m in models])
    return {"models": models, "default": cfg.model, "details": details}


@app.post("/api/models/benchmark")
async def post_model_benchmark(body: dict | None = None):
    """Stream a short completion against the chosen LM Studio model and
    return tokens/sec. Uses the same reasoning_effort as the agent client.
    """
    require_idle(_current_run, "Cannot benchmark during an active run")
    if _bench_lock.locked():
        raise HTTPException(409, "Benchmark already in progress")

    body = body or {}
    cfg = load_snapshot_or_500(_config_mgr)

    model = (body.get("model") or "").strip() or cfg.model
    if not model:
        raise HTTPException(400, "No model specified")

    max_tokens = body.get("max_tokens", 256)
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        raise HTTPException(400, "max_tokens must be an integer")

    async with _bench_lock:
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: benchmark_generation(
                    model,
                    base_url=cfg.base_url,
                    temperature=cfg.temperature,
                    max_tokens=max_tokens,
                    timeout=cfg.timeout,
                    enable_thinking=cfg.enable_thinking,
                ),
            )
        except LLMError as e:
            raise HTTPException(502, str(e)) from e

    py_logger.info(
        f"BENCHMARK {result['model']}  "
        f"{result['tokens_per_sec_gen']} tok/s gen  "
        f"ttft={result['time_to_first_token_s']}s"
    )
    return result


def _project_search_context() -> tuple[str, list[str]]:
    extra = [p["project_root"] for p in _session_store.list_projects()]
    try:
        work_dir = (_config_mgr.load_snapshot().work_dir or "").strip()
    except ConfigError:
        work_dir = ""
    return work_dir, extra


@app.post("/browse-dir")
async def browse_dir(body: dict | None = Body(None)):
    """Open a native OS folder dialog and return the absolute path.

    The browser file picker cannot expose C:\\dev\\dsinvent — only the folder name.
    """
    data = body or {}
    initial = (data.get("initial") or "").strip()
    if not initial:
        try:
            initial = (_config_mgr.load_snapshot().work_dir or "").strip()
        except ConfigError:
            initial = ""
    loop = asyncio.get_running_loop()
    try:
        path = await loop.run_in_executor(_browse_executor, pick_directory, initial or None)
    except BrowseUnavailable as e:
        raise HTTPException(501, str(e)) from e
    except OSError as e:
        raise HTTPException(501, str(e)) from e
    if not path:
        return {"path": None, "cancelled": True}
    return {"path": path, "cancelled": False}


@app.post("/resolve-dir")
async def resolve_dir(body: dict):
    """Turn a bare folder name (from the browser picker) into an absolute path."""
    hint = (body.get("hint") or "").strip()
    if not hint:
        raise HTTPException(400, "hint is required")
    files = body.get("files") or []
    if not isinstance(files, list):
        files = []
    files = [str(f) for f in files if f]
    work_dir, extra = _project_search_context()
    root = resolve_project_root(
        hint,
        work_dir=work_dir,
        default_root=_HERE.parent,
        extra_roots=extra,
        files=files,
    )
    if not root.is_dir():
        return {"path": None, "resolved": False}
    return {"path": str(root), "resolved": True}


@app.get("/projects")
async def list_projects():
    projects = _session_store.list_projects()
    try:
        work_dir = (_config_mgr.load_snapshot().work_dir or "").strip()
    except ConfigError:
        work_dir = ""
    if work_dir:
        keys = {normalize_project_root(p["project_root"]) for p in projects}
        if normalize_project_root(work_dir) not in keys:
            projects.append({
                "project_root": work_dir,
                "session_count": 0,
                "last_used": None,
            })
    return {"projects": projects}


@app.get("/sessions")
async def list_sessions(project_root: str):
    return {"sessions": _session_store.list_sessions(project_root)}


@app.get("/sessions/{session_id}")
async def get_session(session_id: str):
    try:
        session = _session_store.get_session(session_id, include_steps=True)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session id")
    if session is None:
        raise HTTPException(404, "session not found")
    return {"session": session}


@app.patch("/sessions/{session_id}")
async def rename_session(session_id: str, body: dict):
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "title is required")
    try:
        _session_store.rename_session(session_id, title)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session id")
    except SessionNotFound:
        raise HTTPException(404, "session not found")
    return {"ok": True}


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    if _current_run.is_running() and _current_run.session_id == session_id:
        raise HTTPException(409, "Cannot delete the currently running session")
    try:
        _session_store.delete_session(session_id)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session id")
    except SessionNotFound:
        raise HTTPException(404, "session not found")
    return {"ok": True}


@app.get("/status")
async def get_status(session_id: str | None = None):
    sid = session_id or _current_run.session_id
    if sid is None:
        return {
            "status": "idle", "task": None, "project_root": None, "model": None,
            "started_at": None, "finished_at": None, "summary": None, "files_written": [],
            "session_id": None, "execution_mode": None,
            "awaiting_approval": False, "pending_approval": None,
            "awaiting_permission": False, "pending_permission": None,
        }
    try:
        session = _session_store.get_session(sid, include_steps=False)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session_id")
    if session is None:
        raise HTTPException(404, "session not found")

    same_run = sid == _current_run.session_id
    gate = _current_run.approval_gate if same_run else None
    pending = gate.pending if gate is not None else None
    return {
        "status": session["status"],
        "task": session["task"],
        "project_root": session["project_root"],
        "model": session["model"],
        "started_at": session["started_at"],
        "finished_at": session["finished_at"],
        "summary": session["summary"],
        "files_written": session["files_written"],
        "session_id": session["id"],
        "execution_mode": gate.mode if gate is not None else None,
        "awaiting_approval": pending is not None,
        "pending_approval": pending,
        "awaiting_permission": same_run and _current_run.pending_permission is not None,
        "pending_permission": _current_run.pending_permission if same_run else None,
    }


@app.post("/run", status_code=202)
async def post_run(body: dict):
    return await start_run(
        body,
        current=_current_run,
        claim_lock=_run_lock,
        config_mgr=_config_mgr,
        session_store=_session_store,
        executor=_run_executor,
        default_root=_HERE.parent,
        broadcast=_broadcast_event,
        loop=asyncio.get_running_loop(),
    )


@app.delete("/run", status_code=202)
async def delete_run():
    """Request cancellation of the in-flight run.

    Cooperative, not preemptive: a step or LLM call already in flight finishes
    before the run actually stops. The final status becomes "cancelled" once
    run_agent() returns.
    """
    if not _current_run.is_running():
        raise HTTPException(409, "No active run to cancel")
    if _current_run.cancel_event is not None:
        _current_run.cancel_event.set()
    py_logger.warning("RUN CANCEL requested")
    return {"status": "cancelling"}


@app.post("/run/approve")
async def approve_run():
    gate = _current_run.approval_gate
    pending = None if gate is None else gate.pending
    if gate is None or not gate.decide("approved"):
        raise HTTPException(409, "Nothing awaiting approval")
    py_logger.info(f"Approval granted — {format_approval_subject(pending)}")
    return {"ok": True}


@app.post("/run/reject")
async def reject_run():
    gate = _current_run.approval_gate
    pending = None if gate is None else gate.pending
    if gate is None or not gate.decide("rejected"):
        raise HTTPException(409, "Nothing awaiting approval")
    py_logger.warning(f"Approval rejected — {format_approval_subject(pending)}")
    return {"ok": True}


@app.post("/permission/{request_id}")
async def post_permission(request_id: str, body: dict):
    """Resolve a PERMISSION_REQUEST. Body: {decision: allow_once|allow_session|deny}."""
    decision = (body.get("decision") or "").strip()
    if decision not in ("allow_once", "allow_session", "deny"):
        raise HTTPException(400, f"invalid decision: {decision!r}")
    event = PENDING_PERMISSIONS.get(request_id)
    if event is None:
        raise HTTPException(404, "no pending permission request with that id")
    PERMISSION_DECISIONS[request_id] = decision
    event.set()
    py_logger.info(f"Permission {decision} for {request_id}")
    return {"ok": True}


@app.get("/steps")
async def get_steps(session_id: str | None = None):
    sid = session_id or _current_run.session_id
    if sid is None:
        return {"steps": []}
    try:
        steps = _session_store.list_steps(sid)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session_id")
    return {"steps": steps}


@app.post("/clear_logs")
async def clear_logs():
    LOG_BUFFER.clear()
    return {"ok": True}


@app.websocket("/ws/logs")
async def ws_logs(ws: WebSocket) -> None:
    await ws.accept()
    WS_CLIENTS.add(ws)
    for line in list(LOG_BUFFER):
        try:
            await ws.send_text(line)
        except Exception:
            WS_CLIENTS.discard(ws)
            return
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        WS_CLIENTS.discard(ws)


@app.websocket("/ws/events")
async def ws_events(ws: WebSocket) -> None:
    """Structured JSON event stream — one line per Event, for a live action feed."""
    await ws.accept()
    _EVENT_WS_CLIENTS.add(ws)
    for line in list(EVENT_BUFFER):
        try:
            await ws.send_text(line)
        except Exception:
            _EVENT_WS_CLIENTS.discard(ws)
            return
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        _EVENT_WS_CLIENTS.discard(ws)
