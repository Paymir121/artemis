import json
import secrets
import threading
from collections.abc import Callable
from pathlib import Path

from core.path_sandbox import PathSandbox, PathSandboxError, to_posix_relative
from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from core.permissions import is_permission_denied, is_sandbox_escape, rule_allows
from events.bus import EventBus
from events.event_types import (
    Event,
    REASONING_SUMMARY, TOOL_CALL, TOOL_RESULT,
    CONTEXT_TRUNCATED, COMPILE_CHECK_DONE,
    EXEC_STEP_FAILED, ERROR, SESSION_END,
    STEP_START, STEP_DONE, RUN_CANCELLED,
    APPROVAL_REQUESTED, RUN_REJECTED,
    PERMISSION_REQUEST, PERMISSION_RESOLVED,
)
from sessions.exceptions import MemoryWriteDenied
from sessions.manager import MemoryStore
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from schema.final_enforcer import enforce_final
from tools.read_file import is_absent_read
from tools.registry import ToolRegistry


class ApprovalGate:
    """Cooperative pause/resume for plan- and step-level approval — the same
    pattern as cancel_event: not preemptive, a step already in flight always
    finishes; this only blocks the *next* plan/step from starting until
    decide() is called (from api/server.py's /run/approve /run/reject,
    triggered by the user clicking a button in the UI).

    mode is one of "auto" (never gates — request() always returns True
    immediately), "plan" (gates only the plan as a whole), or "manual"
    (gates each mutating step; the plan itself runs straight through)."""

    def __init__(self, mode: str):
        self.mode = mode
        self._decision_event = threading.Event()
        self.pending: dict | None = None
        # Sticks after request() returns — lets a caller (api/server.py's
        # /run coroutine) tell "the run stopped because the user rejected
        # something" apart from "failed" or "was cancelled" once run_agent()
        # has already returned and the gate is no longer waiting on anything.
        self.last_decision: str | None = None

    def request(self, kind: str, payload: dict, cancel_event, bus: EventBus) -> bool:
        if self.mode == "auto":
            return True
        if kind == "plan" and self.mode != "plan":
            return True
        if kind == "step" and self.mode != "manual":
            return True

        self._decision_event.clear()
        self.pending = {"kind": kind, **payload}
        bus.post(Event(kind=APPROVAL_REQUESTED, data=self.pending))
        while not self._decision_event.is_set():
            if cancel_event is not None and cancel_event.is_set():
                self.pending = None
                return False
            self._decision_event.wait(timeout=0.5)
        self.pending = None
        return self.last_decision == "approved"

    def decide(self, decision: str) -> bool:
        """Called from the API thread when the user approves/rejects. Returns
        False if nothing was actually pending (stale/duplicate click)."""
        if self.pending is None:
            return False
        self.last_decision = decision
        self._decision_event.set()
        return True


class Orchestrator:
    EXECUTING = "EXECUTING"
    FAILED    = "FAILED"
    ABORTED   = "ABORTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REJECTED  = "REJECTED"

    def __init__(
        self,
        registry: ToolRegistry,
        memory: MemoryStore,
        bus: EventBus,
        sandbox: PathSandbox,
        budget: ContextBudget,
        project_root: str | Path,
        cancel_event: "threading.Event | None" = None,
        approval_gate: "ApprovalGate | None" = None,
        permission_asker: "Callable[[str, str, str, str, str], str] | None" = None,
        permission_rules: tuple = (),
        run_timeout: float = 60.0,
    ):
        self._registry      = registry
        self._memory        = memory
        self._bus           = bus
        self._sandbox       = sandbox
        self._budget        = budget
        self._root          = Path(project_root).resolve()
        self._cancel_event  = cancel_event
        self._approval_gate = approval_gate
        self._permission_asker = permission_asker
        self._permission_rules = permission_rules
        self._run_timeout   = run_timeout
        self._session_grants: set[str] = set()
        self._state         = self.EXECUTING
        self._written: list[str] = []
        self._compile_checked: set[str] = set()
        self._pending_memory: dict = {}
        self._memory_update_needed = False
        self._step_index = 0
        # event cardinality guards
        self._reasoning_plan_emitted     = False
        self._reasoning_final_emitted    = False
        self._compile_check_done_emitted = False
        self._session_end_emitted        = False
        self._final_summary: str         = ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    @property
    def written(self) -> list[str]:
        return self._written

    @property
    def memory_update_needed(self) -> bool:
        return self._memory_update_needed

    def run_plan(self, plan_raw: str) -> bool:
        """Phase 1: validate plan, execute steps, run compile check."""
        if self._state != self.EXECUTING:
            return False
        if not self._ingest_plan(plan_raw):
            return False
        return self._run_compile_check()

    def complete(self, final_raw: str) -> bool:
        """Phase 2: validate final, write memory, emit SESSION_END."""
        if self._state != self.EXECUTING:
            return False
        if not self._ingest_final(final_raw):
            return False
        if not self._write_memory(self._pending_memory):
            return False
        if not self._session_end_emitted:
            self._bus.post(Event(kind=SESSION_END, data={
                "summary":       self._final_summary,
                "files_written": list(self._written),
            }))
            self._session_end_emitted = True
        self._state = self.COMPLETED
        return True

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _ingest_plan(self, raw: str) -> bool:
        try:
            obj = parse_response(raw)
            validate_response(obj)
        except (ParseError, ValidationError) as e:
            self._state = self.ABORTED
            self._bus.post(Event(kind=ERROR, data={"message": str(e)}))
            return False

        if not self._reasoning_plan_emitted:
            self._bus.post(Event(kind=REASONING_SUMMARY, data={"response_type": "plan"}))
            self._reasoning_plan_emitted = True

        self._memory_update_needed = bool(obj["data"].get("memory_update_needed", False))

        for step in obj["data"]["steps"]:
            if not self._execute_step(step):
                return False

        return True

    def _is_cancelled(self) -> bool:
        """Cooperative cancellation check — not preemptive. A step already in
        flight (e.g. a blocking LLM/tool call) always finishes; this only stops
        the *next* one from starting."""
        if self._cancel_event is None or not self._cancel_event.is_set():
            return False
        if self._state == self.EXECUTING:
            self._state = self.CANCELLED
            self._bus.post(Event(kind=RUN_CANCELLED, data={}))
        return True

    def _execute_step(self, step: dict) -> bool:
        if self._is_cancelled():
            return False
        action = step["action"]
        if action == "MCP":
            path = step.get("path") or step.get("tool") or "mcp"
        elif action == "RUN":
            path = step.get("path") or step.get("command") or ""
        else:
            path = step["path"]
        idx    = self._step_index
        self._step_index += 1

        if action in ("WRITE", "DELETE") and self._approval_gate is not None:
            approved = self._approval_gate.request(
                "step",
                {"index": idx, "action": action, "path": path, "content": step.get("content", "")[:2000]},
                self._cancel_event, self._bus,
            )
            if not approved:
                if self._is_cancelled():
                    # request() returned False because cancel_event fired while
                    # waiting, not because the user clicked reject — _is_cancelled()
                    # already set CANCELLED and posted RUN_CANCELLED for us.
                    return False
                self._state = self.REJECTED
                self._bus.post(Event(kind=RUN_REJECTED, data={"index": idx, "action": action, "path": path}))
                return False

        self._bus.post(Event(kind=STEP_START, data={"index": idx, "action": action, "path": path}))

        if action == "READ":
            ok, status = self._step_read(path)
        elif action == "WRITE":
            ok, status = self._step_write(path, step.get("content", ""))
        elif action == "DELETE":
            ok, status = self._step_delete(path)
        elif action == "VALIDATE":
            ok = self._step_validate(path)
            status = "ok" if ok else "failed"
        elif action == "MCP":
            ok, status = self._step_mcp(step)
        elif action == "RUN":
            ok, status = self._step_run(step)
        else:
            ok = True  # unreachable — validator enforces allowed actions
            status = "ok"

        self._bus.post(Event(kind=STEP_DONE, data={"index": idx, "action": action, "path": path, "status": status}))
        return ok

    def _file_grant_key(self, action: str, path: str) -> str:
        return f"{action}:{self._sandbox._resolve(path)}"

    def _check_permission(
        self,
        action: str,
        *,
        target: str,
        reason: str,
        grant_key: str,
        detail: str = "",
        path: str | None = None,
        command: str | None = None,
        server: str | None = None,
        tool: str | None = None,
    ) -> str:
        """Return allow_once | allow_session | config_allow | deny."""
        if grant_key in self._session_grants:
            return "allow_session"
        if rule_allows(
            self._permission_rules, action,
            path=path, command=command, server=server, tool=tool,
        ):
            self._session_grants.add(grant_key)
            self._bus.post(Event(kind=PERMISSION_RESOLVED, data={
                "request_id": "config", "decision": "config_allow",
                "action": action, "target": target,
            }))
            return "config_allow"
        if self._permission_asker is None:
            return "deny"
        return self._ask_permission(action, target, reason, detail, grant_key)

    def _ask_permission(
        self, action: str, target: str, reason: str, detail: str, grant_key: str,
    ) -> str:
        request_id = secrets.token_hex(8)
        self._bus.post(Event(kind=PERMISSION_REQUEST, data={
            "request_id": request_id, "action": action, "target": target,
            "reason": reason, "detail": detail,
        }))
        decision = self._permission_asker(request_id, action, target, reason, detail)
        if decision not in ("allow_once", "allow_session", "deny"):
            decision = "deny"
        if decision == "allow_session":
            self._session_grants.add(grant_key)
        self._bus.post(Event(kind=PERMISSION_RESOLVED, data={
            "request_id": request_id, "decision": decision,
            "action": action, "target": target,
        }))
        return decision

    def _apply_file_grant(self, action: str, path: str, decision: str):
        """Install a sandbox permit for an allowed escape. Returns the resolved
        path so allow_once can revoke after the one dispatch."""
        if decision not in ("allow_once", "allow_session", "config_allow"):
            return None
        if action == "READ":
            return self._sandbox.allow_read(path)
        return self._sandbox.allow_write(path)

    def _step_read(self, path: str) -> tuple[bool, str]:
        """Return (continue_run, step_status).

        A missing or non-file target is observational: the LLM often guesses
        paths (e.g. config/config.json when the file is config.json). Skipping
        lets later READs and the final summary still run. Sandbox escape asks
        the human (or matches config always_allow); denial is also skippable.
        Real I/O errors still fail the run.
        """
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "read_file", "path": path}))
        result = self._registry.dispatch(
            "read_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
        )
        denied = False
        granted = None
        if not result.ok and is_sandbox_escape(result.content):
            decision = self._check_permission(
                "READ", target=path, reason=result.content,
                grant_key=self._file_grant_key("READ", path), path=path,
            )
            if decision in ("allow_once", "allow_session", "config_allow"):
                granted = self._apply_file_grant("READ", path, decision)
                result = self._registry.dispatch(
                    "read_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
                )
                if decision == "allow_once" and granted is not None:
                    self._sandbox.revoke_read(granted)
            else:
                denied = True
                result = DispatchResult(
                    content=f"permission denied: READ {path}",
                    was_truncated=False, ok=False,
                )

        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content, "truncated": result.was_truncated}))
        if result.was_truncated:
            self._bus.post(Event(kind=CONTEXT_TRUNCATED, data={"path": path}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "READ", "path": path, "reason": result.content}))
            if is_absent_read(result.content) or is_sandbox_escape(result.content) or is_permission_denied(result.content) or denied:
                return True, "skipped"
            self._state = self.FAILED
            return False, "failed"
        return True, "ok"

    def _step_write(self, path: str, content: str) -> tuple[bool, str]:
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "write_file", "path": path}))
        result = self._registry.dispatch(
            "write_file", {"path": path, "content": content}, self._sandbox, "EXECUTION", self._budget
        )
        denied = False
        if not result.ok and is_sandbox_escape(result.content):
            decision = self._check_permission(
                "WRITE", target=path, reason=result.content,
                grant_key=self._file_grant_key("WRITE", path), path=path,
            )
            if decision in ("allow_once", "allow_session", "config_allow"):
                granted = self._apply_file_grant("WRITE", path, decision)
                result = self._registry.dispatch(
                    "write_file", {"path": path, "content": content}, self._sandbox, "EXECUTION", self._budget
                )
                if decision == "allow_once" and granted is not None:
                    self._sandbox.revoke_write(granted)
            else:
                denied = True
                result = DispatchResult(
                    content=f"permission denied: WRITE {path}",
                    was_truncated=False, ok=False,
                )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "WRITE", "path": path, "reason": result.content}))
            if denied or is_permission_denied(result.content) or is_sandbox_escape(result.content):
                return True, "skipped"
            self._state = self.FAILED
            return False, "failed"
        self._track_written(path)
        return True, "ok"

    def _step_delete(self, path: str) -> tuple[bool, str]:
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "delete_file", "path": path}))
        result = self._registry.dispatch(
            "delete_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
        )
        denied = False
        if not result.ok and is_sandbox_escape(result.content):
            decision = self._check_permission(
                "DELETE", target=path, reason=result.content,
                grant_key=self._file_grant_key("DELETE", path), path=path,
            )
            if decision in ("allow_once", "allow_session", "config_allow"):
                granted = self._apply_file_grant("DELETE", path, decision)
                result = self._registry.dispatch(
                    "delete_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
                )
                if decision == "allow_once" and granted is not None:
                    self._sandbox.revoke_write(granted)
            else:
                denied = True
                result = DispatchResult(
                    content=f"permission denied: DELETE {path}",
                    was_truncated=False, ok=False,
                )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "DELETE", "path": path, "reason": result.content}))
            if denied or is_permission_denied(result.content) or is_sandbox_escape(result.content):
                return True, "skipped"
            self._state = self.FAILED
            return False, "failed"
        posix = self._canonical_path(path)
        if posix in self._written:
            self._written.remove(posix)
        return True, "ok"

    def _step_mcp(self, step: dict) -> tuple[bool, str]:
        server = step.get("server", "")
        tool   = step.get("tool", "")
        args   = step.get("args", {})
        target = f"{server}.{tool}"
        detail = _mcp_detail(args)
        decision = self._check_permission(
            "MCP", target=target, reason="MCP call requires permission",
            grant_key=f"MCP:{server}:{tool}", detail=detail,
            server=server, tool=tool,
        )
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "use_mcp_tool", "server": server, "path": tool}))
        if decision not in ("allow_once", "allow_session", "config_allow"):
            reason = f"permission denied: MCP {target}"
            self._bus.post(Event(kind=TOOL_RESULT, data={"content": reason}))
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "MCP", "path": tool, "reason": reason}))
            return True, "skipped"
        result = self._registry.dispatch(
            "use_mcp_tool",
            {"server": server, "tool": tool, "args": args},
            self._sandbox,
            "EXECUTION",
            self._budget,
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "MCP", "path": tool, "reason": result.content}))
            self._state = self.FAILED
            return False, "failed"
        return True, "ok"

    def _step_run(self, step: dict) -> tuple[bool, str]:
        command = step.get("command") or step.get("path") or ""
        cwd = step.get("cwd") or None
        target = command
        decision = self._check_permission(
            "RUN", target=target, reason="shell command requires permission",
            grant_key=f"RUN:{command}", detail=f"cwd={cwd}" if cwd else "",
            command=command,
        )
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "run_command", "path": command}))
        if decision not in ("allow_once", "allow_session", "config_allow"):
            reason = f"permission denied: RUN {command}"
            self._bus.post(Event(kind=TOOL_RESULT, data={"content": reason}))
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "RUN", "path": command, "reason": reason}))
            return True, "skipped"
        result = self._registry.dispatch(
            "run_command",
            {"command": command, "cwd": cwd, "timeout": self._run_timeout},
            self._sandbox, "EXECUTION", self._budget,
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={
            "content": result.content, "truncated": result.was_truncated,
        }))
        if result.was_truncated:
            self._bus.post(Event(kind=CONTEXT_TRUNCATED, data={"path": command}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "RUN", "path": command, "reason": result.content}))
            self._state = self.FAILED
            return False, "failed"
        return True, "ok"

    def _step_validate(self, path: str) -> bool:
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "compile_check", "path": path}))
        result = self._registry.dispatch(
            "compile_check", {"paths": [path]}, self._sandbox, "VALIDATION", self._budget
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "VALIDATE", "path": path, "reason": result.content}))
            self._state = self.FAILED
            return False
        canonical = self._canonical_path(path)
        if canonical is not None:
            self._compile_checked.add(canonical)
        return True

    def _run_compile_check(self) -> bool:
        if self._state != self.EXECUTING:
            return False
        # Skip files that already got an explicit VALIDATE step — no need to
        # py_compile them a second time in this final sweep.
        pending = [p for p in self._written if p.endswith(".py") and p not in self._compile_checked]
        if not pending:
            return True
        result = self._registry.dispatch(
            "compile_check", {"paths": pending}, self._sandbox, "VALIDATION", self._budget
        )
        parsed = json.loads(result.content)
        if not self._compile_check_done_emitted:
            self._bus.post(Event(kind=COMPILE_CHECK_DONE, data=parsed))
            self._compile_check_done_emitted = True
        if not parsed["all_ok"]:
            self._state = self.FAILED
            return False
        return True

    def resume(self) -> None:
        """Bring the orchestrator back to EXECUTING after FAILED or ABORTED so
        an error-recovery plan (agent/runner.py) can be ingested without losing
        already-completed work (_written, _step_index, _compile_checked).

        Unlike the plan-repair loop — which replaces the Orchestrator wholesale
        because ABORTED there means nothing has executed yet — error recovery
        can follow a real execution failure with steps already done, so the
        same instance must be reused."""
        if self._state in (self.FAILED, self.ABORTED):
            self._state = self.EXECUTING

    def abort(self, reason: str) -> None:
        """Terminally fail the run. Call after repair retries (agent/runner.py)
        are exhausted for a final response that keeps failing _ingest_final —
        _ingest_final itself no longer aborts on a bad response, so a retry
        with a corrected final_raw can still call complete() again. Idempotent."""
        if self._state == self.EXECUTING:
            self._state = self.ABORTED
            self._bus.post(Event(kind=ERROR, data={"message": f"Aborted: {reason}"}))

    def _ingest_final(self, raw: str) -> bool:
        if self._state != self.EXECUTING:
            return False
        try:
            obj = parse_response(raw)
            validate_response(obj)
            enforce_final(obj, self._written)
        except (ParseError, ValidationError) as e:
            # Stays EXECUTING (not ABORTED) — a corrected final_raw can be
            # retried via complete() again; the caller decides when to give
            # up and call abort() instead.
            self._bus.post(Event(kind=ERROR, data={"message": str(e)}))
            return False

        if not self._reasoning_final_emitted:
            self._bus.post(Event(kind=REASONING_SUMMARY, data={"response_type": "final"}))
            self._reasoning_final_emitted = True

        self._pending_memory  = obj["data"].get("memory_updates", {})
        self._final_summary   = str(obj["data"].get("summary", ""))
        return True

    def _write_memory(self, updates: dict) -> bool:
        if self._state != self.EXECUTING:
            return False
        for filename, content in updates.items():
            try:
                self._memory.write_file(filename, content)
            except (MemoryWriteDenied, OSError) as e:
                self._bus.post(Event(kind=ERROR, data={"message": str(e)}))
                self._state = self.FAILED
                return False
        return True

    def _canonical_path(self, path: str) -> str | None:
        try:
            resolved = self._sandbox.validate(path)
            return to_posix_relative(resolved, self._root)
        except (PathSandboxError, ValueError):
            return None

    def _track_written(self, path: str) -> None:
        posix = self._canonical_path(path)
        if posix is not None and posix not in self._written:
            self._written.append(posix)


def _mcp_detail(args) -> str:
    """JSON of MCP args for the permission UI — the human needs to see the
    actual SQL/payload, not just server.tool. Capped so a huge blob doesn't
    blow the websocket frame."""
    try:
        text = json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(args)
    if len(text) > 4000:
        return text[:4000] + "…"
    return text
