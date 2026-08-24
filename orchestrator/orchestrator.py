import json
import threading
from pathlib import Path

from core.path_sandbox import PathSandbox
from core.context_budget import ContextBudget
from events.bus import EventBus
from events.event_types import (
    Event,
    REASONING_SUMMARY, TOOL_CALL, TOOL_RESULT,
    CONTEXT_TRUNCATED, COMPILE_CHECK_DONE,
    EXEC_STEP_FAILED, ERROR, SESSION_END,
    STEP_START, STEP_DONE, RUN_CANCELLED,
)
from memory.manager import MemoryManager, MemoryWriteDenied
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from schema.final_enforcer import enforce_final
from tools.read_file import is_absent_read
from tools.registry import ToolRegistry
from utils.path_utils import to_posix_relative


class Orchestrator:
    EXECUTING = "EXECUTING"
    FAILED    = "FAILED"
    ABORTED   = "ABORTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"

    def __init__(
        self,
        registry: ToolRegistry,
        memory: MemoryManager,
        bus: EventBus,
        sandbox: PathSandbox,
        budget: ContextBudget,
        project_root: str | Path,
        cancel_event: "threading.Event | None" = None,
    ):
        self._registry      = registry
        self._memory        = memory
        self._bus           = bus
        self._sandbox       = sandbox
        self._budget        = budget
        self._root          = Path(project_root).resolve()
        self._cancel_event  = cancel_event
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

    def run(self, plan_raw: str, final_raw: str) -> bool:
        if not self.run_plan(plan_raw):
            return False
        return self.complete(final_raw)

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
        path   = step["path"]
        idx    = self._step_index
        self._step_index += 1

        self._bus.post(Event(kind=STEP_START, data={"index": idx, "action": action, "path": path}))

        if action == "READ":
            ok, status = self._step_read(path)
        elif action == "WRITE":
            ok = self._step_write(path, step.get("content", ""))
            status = "ok" if ok else "failed"
        elif action == "DELETE":
            ok = self._step_delete(path)
            status = "ok" if ok else "failed"
        elif action == "VALIDATE":
            ok = self._step_validate(path)
            status = "ok" if ok else "failed"
        elif action == "MCP":
            ok = self._step_mcp(step)
            status = "ok" if ok else "failed"
        else:
            ok = True  # unreachable — validator enforces allowed actions
            status = "ok"

        self._bus.post(Event(kind=STEP_DONE, data={"index": idx, "action": action, "path": path, "status": status}))
        return ok

    def _step_read(self, path: str) -> tuple[bool, str]:
        """Return (continue_run, step_status).

        A missing or non-file target is observational: the LLM often guesses
        paths (e.g. config/config.json when the file is config.json). Skipping
        lets later READs and the final summary still run. Sandbox / I/O errors
        that are not absence still fail the run.
        """
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "read_file", "path": path}))
        result = self._registry.dispatch(
            "read_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content, "truncated": result.was_truncated}))
        if result.was_truncated:
            self._bus.post(Event(kind=CONTEXT_TRUNCATED, data={"path": path}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "READ", "path": path, "reason": result.content}))
            if is_absent_read(result.content):
                return True, "skipped"
            self._state = self.FAILED
            return False, "failed"
        return True, "ok"

    def _step_write(self, path: str, content: str) -> bool:
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "write_file", "path": path}))
        result = self._registry.dispatch(
            "write_file", {"path": path, "content": content}, self._sandbox, "EXECUTION", self._budget
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "WRITE", "path": path, "reason": result.content}))
            self._state = self.FAILED
            return False
        self._track_written(path)
        return True

    def _step_delete(self, path: str) -> bool:
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "delete_file", "path": path}))
        result = self._registry.dispatch(
            "delete_file", {"path": path}, self._sandbox, "EXECUTION", self._budget
        )
        self._bus.post(Event(kind=TOOL_RESULT, data={"content": result.content}))
        if not result.ok:
            self._bus.post(Event(kind=EXEC_STEP_FAILED, data={"action": "DELETE", "path": path, "reason": result.content}))
            self._state = self.FAILED
            return False
        posix = self._canonical_path(path)
        if posix in self._written:
            self._written.remove(posix)
        return True

    def _step_mcp(self, step: dict) -> bool:
        server = step.get("server", "")
        tool   = step.get("tool", "")
        args   = step.get("args", {})
        self._bus.post(Event(kind=TOOL_CALL, data={"tool": "use_mcp_tool", "server": server, "path": tool}))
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
            return False
        return True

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
        except Exception:
            return None

    def _track_written(self, path: str) -> None:
        posix = self._canonical_path(path)
        if posix is not None and posix not in self._written:
            self._written.append(posix)
