"""
FastAPI server for Artemis agent.
All agent events flow through py_logger → WebLogHandler → push_log → /ws/logs.
"""

import asyncio
import dataclasses
import json
import logging
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agent.runner import run_agent
from config.manager import ConfigError, ConfigManager, merge_mcp_servers
from events.bus import EventBus
from events.event_types import (
    Event, STEP_START, STEP_DONE, TOOL_RESULT, TOOL_CALL, EXEC_STEP_FAILED, SESSION_END,
    CONTEXT_ENV_DETECTED,
)
from llm.client import list_models, get_model_info, benchmark_generation, LLMError
from logger.broadcast import set_main_loop, get_main_loop
from logger.logger import py_logger, WS_CLIENTS, LOG_BUFFER
from sessions.db import DEFAULT_DB_PATH
from sessions.manager import InvalidSessionId, SessionNotFound, SessionStore

_HERE       = Path(__file__).resolve().parent
_STATIC_DIR = _HERE.parent / "static"
_config_mgr = ConfigManager()
_session_store = SessionStore(db_path=DEFAULT_DB_PATH)


class _UvicornWsNoiseFilter(logging.Filter):
    """Drop uvicorn's WebSocket handshake INFO lines (accepted / open / closed)."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if msg.startswith("connection open") or msg.startswith("connection closed"):
            return False
        if '"WebSocket ' in msg and "[accepted]" in msg:
            return False
        return True


def _silence_uvicorn_ws_logs() -> None:
    log = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, _UvicornWsNoiseFilter) for f in log.filters):
        log.addFilter(_UvicornWsNoiseFilter())


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Capture the loop that's actually serving requests, so worker threads
    # (run_agent runs in run_in_executor) can hand events back to it via
    # asyncio.run_coroutine_threadsafe() instead of the thread-local
    # asyncio.get_running_loop().
    set_main_loop(asyncio.get_running_loop())
    _silence_uvicorn_ws_logs()
    yield


app = FastAPI(title="Artemis", docs_url=None, redoc_url=None, lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# ── Runtime state ──────────────────────────────────────────────────────────

_run_lock = asyncio.Lock()
_bench_lock = asyncio.Lock()

# run_agent() is a long, fully synchronous call (up to cfg.timeout seconds per
# LLM request). Give it its own single-worker pool so a run never queues
# behind — or blocks — the default executor's other users (e.g. /api/models).
_run_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="artemis-run")

# Every /run creates a persisted AgentSession (sessions/manager.py) — this is
# now just the minimal bookkeeping needed for fast concurrency/cancellation
# checks. Everything else (task, summary, steps, files_written, history) lives
# in the sessions DB and is looked up by session_id when needed.
_current_run: dict[str, Any] = {
    "status":        "idle",   # idle | running | succeeded | failed | cancelled
    "session_id":    None,
    "project_root":  None,
    "_cancel_event": None,     # threading.Event for the in-flight run, if any (internal — not in /status)
}

# ── Live event transport (/ws/events) ───────────────────────────────────────
# Structured JSON stream of every agent event — read/write actions, LLM calls,
# tool results — for a live action feed. Separate from /ws/logs, which stays
# a plain-text stream for debugging.

_EVENT_WS_CLIENTS: set[WebSocket] = set()
EVENT_BUFFER: deque[str] = deque(maxlen=500)

_LOG_TRUNCATE_KINDS = {TOOL_RESULT, TOOL_CALL}
_LOG_MAX_CONTENT    = 200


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
    loop = get_main_loop()
    if loop is None:
        return
    for ws in list(_EVENT_WS_CLIENTS):
        try:
            asyncio.run_coroutine_threadsafe(ws.send_text(line), loop)
        except Exception:
            pass


# ── Pages ──────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return FileResponse(_STATIC_DIR / "index.html", media_type="text/html")


@app.get("/settings")
async def settings_page():
    return FileResponse(_STATIC_DIR / "settings.html", media_type="text/html")


# ── Temporary battle-test helpers (UI button) ─────────────────────────────

def _battle_root() -> Path:
    return _HERE.parent / "output" / "battle"


@app.get("/battle/api")
async def battle_api():
    """Stand-in for a free public IP API, served locally."""
    return {"ip": "203.0.113.7", "source": "battle-api"}


@app.post("/battle/prepare")
async def battle_prepare():
    """Seed an isolated project so the four-prompt UI battle can run safely."""
    root = _battle_root()
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.txt").write_text("old notes — delete me\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text(
        "# Knowledge\nCANON_TOKEN=artemis-kb-7f3a\n", encoding="utf-8",
    )
    skill = root / ".artemis" / "skills" / "notes" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(
        "---\n"
        "description: notes MCP skill знаний заполнить\n"
        "---\n"
        "SKILL_TOKEN=artemis-skill-9c21\n",
        encoding="utf-8",
    )
    return {
        "project_root": str(root),
        "prompts": [
            "Удали файл notes.txt.",
            "Создай файл notes.txt заново. Короткий черновик достаточный.",
            "Заполни notes.txt тем, что доступно по MCP, skill notes и базе знаний.",
            "Проверь бесплатный API {api_url} через MCP http_get и вставь ответ в notes.txt.",
        ],
    }


# ── Config API ─────────────────────────────────────────────────────────────

@app.get("/config")
async def get_config():
    return JSONResponse(_config_mgr.read_raw())


@app.put("/config")
async def put_config(body: dict):
    if _current_run["status"] == "running":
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
    if _current_run["status"] == "running":
        raise HTTPException(409, "Cannot modify config during an active run")

    section = (body.get("section") or "").strip()
    data    = body.get("data") or {}

    valid_sections = {"llm", "context", "agent", "api", "prompts", "routing", "mcp", "context_layers"}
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


@app.post("/context_layers/rescan")
async def rescan_context_layers():
    """Manual re-run of the same detection ensure_context_layers_seeded() does
    on first run — only fires on request, never overwrites silently otherwise."""
    if _current_run["status"] == "running":
        raise HTTPException(409, "Cannot rescan during an active run")

    from agent.env_detect import detect_agent_environment
    detection = detect_agent_environment()

    current = _config_mgr.read_raw()
    current.setdefault("context_layers", {})["import"] = {
        "canon_files": detection["canon_files"],
        "skills_dirs": detection["skills_dirs"],
    }
    merge_mcp_servers(current, detection.get("mcp_servers") or [])
    try:
        _config_mgr.write_raw(current)
    except ValueError as e:
        raise HTTPException(422, str(e))

    py_logger.info(f"Context layers rescanned: {detection['found']}")
    return {"ok": True, "detected": detection}


# ── Models API ─────────────────────────────────────────────────────────────

@app.get("/api/models")
async def get_models():
    """Return list of models available in LM Studio with rich info."""
    loop = asyncio.get_event_loop()
    try:
        cfg = _config_mgr.load_snapshot()
    except ConfigError as e:
        raise HTTPException(500, f"Invalid config.json: {e}")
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


@app.post("/api/models/benchmark")
async def post_model_benchmark(body: dict | None = None):
    """Stream a short completion against the chosen LM Studio model and
    return tokens/sec. Uses the same reasoning_effort as the agent client.
    """
    if _current_run["status"] == "running":
        raise HTTPException(409, "Cannot benchmark during an active run")
    if _bench_lock.locked():
        raise HTTPException(409, "Benchmark already in progress")

    body = body or {}
    try:
        cfg = _config_mgr.load_snapshot()
    except ConfigError as e:
        raise HTTPException(500, f"Invalid config.json: {e}")

    model = (body.get("model") or "").strip() or cfg.model
    if not model:
        raise HTTPException(400, "No model specified")

    max_tokens = body.get("max_tokens", 256)
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        raise HTTPException(400, "max_tokens must be an integer")

    async with _bench_lock:
        loop = asyncio.get_event_loop()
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


# ── Sessions API ───────────────────────────────────────────────────────────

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
    if _current_run["status"] == "running" and _current_run["session_id"] == session_id:
        raise HTTPException(409, "Cannot delete the currently running session")
    try:
        _session_store.delete_session(session_id)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session id")
    except SessionNotFound:
        raise HTTPException(404, "session not found")
    return {"ok": True}


# ── Run API ────────────────────────────────────────────────────────────────

@app.get("/status")
async def get_status(session_id: str | None = None):
    sid = session_id or _current_run["session_id"]
    if sid is None:
        return {
            "status": "idle", "task": None, "project_root": None, "model": None,
            "started_at": None, "finished_at": None, "summary": None, "files_written": [],
            "session_id": None,
        }
    try:
        session = _session_store.get_session(sid, include_steps=False)
    except InvalidSessionId:
        raise HTTPException(400, "invalid session_id")
    if session is None:
        raise HTTPException(404, "session not found")
    return {
        "status":        session["status"],
        "task":          session["task"],
        "project_root":  session["project_root"],
        "model":         session["model"],
        "started_at":    session["started_at"],
        "finished_at":   session["finished_at"],
        "summary":       session["summary"],
        "files_written": session["files_written"],
        "session_id":    session["id"],
    }


@app.post("/run", status_code=202)
async def post_run(body: dict):
    task = (body.get("task") or "").strip()
    if not task:
        raise HTTPException(400, "task is required")

    if _current_run["status"] == "running":
        raise HTTPException(409, "An agent run is already in progress")

    # First run since install/update only — seeds context_layers.import from
    # whatever agent tooling is already on this machine. No-op on every
    # later call (see ConfigManager.ensure_context_layers_seeded).
    env_detection = _config_mgr.ensure_context_layers_seeded()

    try:
        cfg = _config_mgr.load_snapshot()
    except ConfigError as e:
        raise HTTPException(500, f"Invalid config.json: {e}")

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

    # Every run belongs to a session — no anonymous runs. An incoming
    # session_id continues that conversation (isolated memory_md + prior
    # steps); otherwise a new session is created. Frontend: empty select
    # → new session; a chosen row → this id.
    incoming_sid = (body.get("session_id") or "").strip() or None
    step_offset = 0
    if incoming_sid:
        try:
            existing = _session_store.get_session(incoming_sid, include_steps=False)
        except InvalidSessionId:
            raise HTTPException(400, "invalid session_id")
        if existing is None:
            raise HTTPException(404, "session not found")
        session_id = incoming_sid
        _session_store.reopen_session(
            session_id, task=task, model=cfg.model, routing_mode=cfg.routing_mode,
        )
        step_offset = len(_session_store.list_steps(session_id))
    else:
        session_id = _session_store.create_session(
            project_root=str(root), task=task, model=cfg.model, routing_mode=cfg.routing_mode,
        )
    _session_store.add_user_turn(session_id, task)

    loop = asyncio.get_event_loop()
    cancel_event = threading.Event()

    _current_run.update({
        "status":        "running",
        "session_id":    session_id,
        "project_root":  str(root),
        "_cancel_event": cancel_event,
    })

    py_logger.info(
        f"RUN START — task={task!r}  root={root}  model={cfg.model}  "
        f"session={session_id}  thinking={'on' if cfg.enable_thinking else 'off'}"
    )

    # Scoped to this one /run call — captures the SESSION_END event's
    # summary/files_written for mark_finished() below. SESSION_END only
    # fires on full success, so this stays {} for failed/cancelled runs,
    # which mark_finished() handles fine (summary=None, files_written=[]).
    _result_holder: dict = {}

    def _on_event(event) -> None:
        if event.kind in _LOG_TRUNCATE_KINDS:
            data = dict(event.data)
            content = str(data.get("content", ""))
            if len(content) > _LOG_MAX_CONTENT:
                data["content"] = content[:_LOG_MAX_CONTENT] + f"… [{len(content) - _LOG_MAX_CONTENT} chars]"
        else:
            data = event.data
        py_logger.info(f"[{event.kind}] {data}")
        _broadcast_event(event.kind, data, event.timestamp, session_id=session_id)
        if event.kind == STEP_START:
            d = event.data
            _session_store.add_step(
                session_id, index=d["index"] + step_offset, action=d["action"], path=d["path"],
            )
        elif event.kind == STEP_DONE:
            d = event.data
            _session_store.update_step_status(
                session_id, index=d["index"] + step_offset, status=d["status"],
            )
        elif event.kind == EXEC_STEP_FAILED:
            d = event.data
            reason = str(d.get("reason", ""))
            if len(reason) > 300:
                reason = reason[:300] + "…"
            _session_store.update_step_result(
                session_id, action=d.get("action", ""), path=d.get("path", ""), result=reason,
            )
        elif event.kind == SESSION_END:
            d = event.data
            _result_holder["summary"]       = d.get("summary", "")
            _result_holder["files_written"] = d.get("files_written", [])

    bus = EventBus(on_post=_on_event)
    if env_detection is not None:
        bus.post(Event(kind=CONTEXT_ENV_DETECTED, data=env_detection))

    async def _run() -> None:
        async with _run_lock:
            success = await loop.run_in_executor(
                _run_executor, run_agent, task, root, cfg, bus, cancel_event, session_id, _session_store,
            )
            if cancel_event.is_set():
                status = "cancelled"
                py_logger.warning("RUN COMPLETE — cancelled")
            elif success:
                status = "succeeded"
                py_logger.success("RUN COMPLETE — succeeded")
            else:
                status = "failed"
                py_logger.error("RUN COMPLETE — failed")
            _session_store.mark_finished(
                session_id, status=status,
                summary=_result_holder.get("summary"),
                files_written=_result_holder.get("files_written", []),
            )
            _current_run["status"] = status

    asyncio.create_task(_run())

    return {"status": "running", "task": task, "root": str(root), "model": cfg.model, "session_id": session_id}


@app.delete("/run", status_code=202)
async def delete_run():
    """Request cancellation of the in-flight run.

    Cooperative, not preemptive: a step or LLM call already in flight finishes
    before the run actually stops (see Orchestrator._is_cancelled /
    agent.runner._llm_with_retry). The final status becomes "cancelled" once
    run_agent() returns.
    """
    if _current_run["status"] != "running":
        raise HTTPException(409, "No active run to cancel")
    cancel_event = _current_run.get("_cancel_event")
    if cancel_event is not None:
        cancel_event.set()
    py_logger.warning("RUN CANCEL requested")
    return {"status": "cancelling"}


@app.get("/steps")
async def get_steps(session_id: str | None = None):
    sid = session_id or _current_run["session_id"]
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


@app.websocket("/ws/events")
async def ws_events(ws: WebSocket) -> None:
    """Structured JSON event stream — one line per Event, for a live action feed."""
    await ws.accept()
    _EVENT_WS_CLIENTS.add(ws)
    for line in list(EVENT_BUFFER):
        try:
            await ws.send_text(line)
        except Exception:
            break
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        _EVENT_WS_CLIENTS.discard(ws)
