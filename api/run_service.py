"""Use-case layer for POST /run — session setup, event sink, executor handoff."""

from __future__ import annotations

import asyncio
import dataclasses
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException

from agent.runner import run_agent
from api.battle import apply_battle_run_config
from api.http import load_snapshot_or_500
from api.state import CurrentRun
from config.manager import ConfigManager
from core.project_root import resolve_project_root
from events.bus import EventBus
from events.event_types import (
    Event, STEP_START, STEP_DONE, TOOL_RESULT, TOOL_CALL, EXEC_STEP_FAILED, SESSION_END,
    CONTEXT_ENV_DETECTED,
)
from logger.logger import py_logger
from orchestrator.orchestrator import ApprovalGate
from sessions.manager import InvalidSessionId, SessionStore

_EXECUTION_MODES = {"auto", "plan", "manual"}
_LOG_TRUNCATE_KINDS = {TOOL_RESULT, TOOL_CALL}
_LOG_MAX_CONTENT = 200
_PERMISSION_TIMEOUT_SECONDS = 600

PENDING_PERMISSIONS: dict[str, threading.Event] = {}
PERMISSION_DECISIONS: dict[str, str] = {}


def format_approval_subject(pending: dict | None) -> str:
    if not pending:
        return "unknown"
    kind = pending.get("kind", "?")
    if kind == "plan":
        n = len(pending.get("steps") or [])
        return f"plan ({n} steps)"
    return f"step {pending.get('index')} {pending.get('action')} {pending.get('path')}"


def make_permission_asker(current: CurrentRun, cancel_event: threading.Event):
    def ask(request_id: str, action: str, target: str, reason: str, detail: str = "") -> str:
        event = threading.Event()
        PENDING_PERMISSIONS[request_id] = event
        current.pending_permission = {
            "request_id": request_id,
            "action": action,
            "target": target,
            "reason": reason,
            "detail": detail,
        }
        try:
            deadline = time.monotonic() + _PERMISSION_TIMEOUT_SECONDS
            while not event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    return "deny"
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "deny"
                event.wait(timeout=min(1.0, remaining))
            return PERMISSION_DECISIONS.get(request_id, "deny")
        finally:
            PENDING_PERMISSIONS.pop(request_id, None)
            PERMISSION_DECISIONS.pop(request_id, None)
            pending = current.pending_permission or {}
            if pending.get("request_id") == request_id:
                current.pending_permission = None

    return ask


class RunEventSink:
    def __init__(self, session_id: str, step_offset: int, session_store: SessionStore, broadcast):
        self.session_id = session_id
        self.step_offset = step_offset
        self.session_store = session_store
        self.broadcast = broadcast
        self.result: dict = {}

    def __call__(self, event) -> None:
        if event.kind in _LOG_TRUNCATE_KINDS:
            data = dict(event.data)
            content = str(data.get("content", ""))
            if len(content) > _LOG_MAX_CONTENT:
                data["content"] = content[:_LOG_MAX_CONTENT] + f"… [{len(content) - _LOG_MAX_CONTENT} chars]"
        else:
            data = event.data
        py_logger.info(f"[{event.kind}] {data}")
        self.broadcast(event.kind, data, event.timestamp, session_id=self.session_id)
        if event.kind == STEP_START:
            d = event.data
            self.session_store.add_step(
                self.session_id, index=d["index"] + self.step_offset, action=d["action"], path=d["path"],
            )
        elif event.kind == STEP_DONE:
            d = event.data
            self.session_store.update_step_status(
                self.session_id, index=d["index"] + self.step_offset, status=d["status"],
            )
        elif event.kind == EXEC_STEP_FAILED:
            d = event.data
            reason = str(d.get("reason", ""))
            if len(reason) > 300:
                reason = reason[:300] + "…"
            self.session_store.update_step_result(
                self.session_id, action=d.get("action", ""), path=d.get("path", ""), result=reason,
            )
        elif event.kind == SESSION_END:
            d = event.data
            self.result["summary"] = d.get("summary", "")
            self.result["files_written"] = d.get("files_written", [])


async def execute_run(
    *,
    loop: asyncio.AbstractEventLoop,
    executor: ThreadPoolExecutor,
    task: str,
    root: Path,
    cfg,
    bus: EventBus,
    cancel_event: threading.Event,
    session_id: str,
    session_store: SessionStore,
    approval_gate: ApprovalGate,
    permission_asker,
    current: CurrentRun,
    result_holder: dict,
) -> None:
    status = "failed"
    try:
        success = await loop.run_in_executor(
            executor, run_agent, task, root, cfg, bus, cancel_event, session_id,
            session_store, approval_gate, permission_asker,
        )
        if cancel_event.is_set():
            status = "cancelled"
            py_logger.warning("RUN COMPLETE — cancelled")
        elif success:
            status = "succeeded"
            py_logger.success("RUN COMPLETE — succeeded")
        elif approval_gate.last_decision == "rejected":
            status = "rejected"
            py_logger.warning("RUN COMPLETE — rejected")
        else:
            status = "failed"
            py_logger.error("RUN COMPLETE — failed")
    except Exception:
        py_logger.exception("RUN COMPLETE — crashed")
        status = "failed"
    finally:
        try:
            session_store.mark_finished(
                session_id, status=status,
                summary=result_holder.get("summary"),
                files_written=result_holder.get("files_written", []),
            )
        except Exception:
            py_logger.exception("Failed to persist session finish")
        current.finish(status)


async def start_run(
    body: dict,
    *,
    current: CurrentRun,
    claim_lock: asyncio.Lock,
    config_mgr: ConfigManager,
    session_store: SessionStore,
    executor: ThreadPoolExecutor,
    default_root: Path,
    broadcast,
    loop: asyncio.AbstractEventLoop,
) -> dict:
    task = (body.get("task") or "").strip()
    if not task:
        raise HTTPException(400, "task is required")

    config_mgr.ensure_builtin_mcp()
    env_detection = config_mgr.ensure_context_layers_seeded()
    cfg = load_snapshot_or_500(config_mgr)

    project_root_str = (body.get("project_root") or "").strip()
    if project_root_str:
        extra = [p["project_root"] for p in session_store.list_projects()]
        root = resolve_project_root(
            project_root_str,
            work_dir=cfg.work_dir,
            default_root=default_root,
            extra_roots=extra,
        )
    elif cfg.work_dir:
        root = Path(cfg.work_dir).expanduser().resolve()
    else:
        root = default_root
    if not root.is_dir():
        raise HTTPException(400, f"project_root not found: {root}")

    cfg = apply_battle_run_config(cfg, root)

    model_override = (body.get("model") or "").strip()
    if model_override:
        cfg = dataclasses.replace(cfg, model=model_override)

    routing_override = (body.get("routing_mode") or "").strip()
    if routing_override:
        cfg = dataclasses.replace(cfg, routing_mode=routing_override)

    execution_mode = (body.get("execution_mode") or cfg.execution_mode or "auto").strip()
    if execution_mode not in _EXECUTION_MODES:
        raise HTTPException(
            400, f"Unknown execution_mode: {execution_mode!r}. Valid: {_EXECUTION_MODES}"
        )
    cfg = dataclasses.replace(cfg, execution_mode=execution_mode)

    incoming_sid = (body.get("session_id") or "").strip() or None
    step_offset = 0

    async with claim_lock:
        if current.is_running():
            raise HTTPException(409, "An agent run is already in progress")

        if incoming_sid:
            try:
                existing = session_store.get_session(incoming_sid, include_steps=False)
            except InvalidSessionId:
                raise HTTPException(400, "invalid session_id") from None
            if existing is None:
                raise HTTPException(404, "session not found")
            session_id = incoming_sid
            session_store.reopen_session(
                session_id, task=task, model=cfg.model, routing_mode=cfg.routing_mode,
            )
            step_offset = len(session_store.list_steps(session_id))
        else:
            session_id = session_store.create_session(
                project_root=str(root), task=task, model=cfg.model, routing_mode=cfg.routing_mode,
            )

        cancel_event = threading.Event()
        approval_gate = ApprovalGate(execution_mode)
        permission_asker = make_permission_asker(current, cancel_event)
        current.begin(session_id, str(root), cancel_event, approval_gate)

    py_logger.info(
        f"RUN START — task={task!r}  root={root}  model={cfg.model}  "
        f"session={session_id}  thinking={'on' if cfg.enable_thinking else 'off'}  "
        f"execution_mode={execution_mode}"
    )

    sink = RunEventSink(session_id, step_offset, session_store, broadcast)
    bus = EventBus(on_post=sink)
    if env_detection is not None:
        bus.post(Event(kind=CONTEXT_ENV_DETECTED, data=env_detection))

    asyncio.create_task(execute_run(
        loop=loop, executor=executor, task=task, root=root, cfg=cfg, bus=bus,
        cancel_event=cancel_event, session_id=session_id, session_store=session_store,
        approval_gate=approval_gate, permission_asker=permission_asker,
        current=current, result_holder=sink.result,
    ))

    return {
        "status": "running", "task": task, "root": str(root),
        "model": cfg.model, "session_id": session_id,
    }
