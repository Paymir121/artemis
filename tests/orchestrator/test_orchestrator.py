import json

import pytest

from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from events.event_types import (
    ERROR, EXEC_STEP_FAILED, SESSION_END, STEP_DONE, STEP_START,
)
from orchestrator.orchestrator import Orchestrator
from tests.conftest import make_session_memory


class FakeRegistry:
    """Scripted stand-in for ToolRegistry — no real file I/O, no subprocess."""

    def __init__(self, responses: dict):
        # responses: tool_name -> DispatchResult, or tool_name -> list[DispatchResult]
        # (list is popped in call order, for tools invoked more than once per test)
        self._responses = responses
        self.calls: list[tuple[str, dict, str]] = []

    def dispatch(self, name, args, sandbox, stage, budget):
        self.calls.append((name, dict(args), stage))
        resp = self._responses[name]
        if isinstance(resp, list):
            return resp.pop(0)
        return resp


@pytest.fixture
def orch_factory(tmp_root, sandbox, recording_bus):
    def _make(registry) -> Orchestrator:
        return Orchestrator(
            registry=registry,
            memory=make_session_memory(tmp_root),
            bus=recording_bus,
            sandbox=sandbox,
            budget=ContextBudget(131072),
            project_root=tmp_root,
        )
    return _make


def _plan_raw(steps, affected_files=None, memory_update_needed=False) -> str:
    data = {"steps": steps, "memory_update_needed": memory_update_needed}
    if affected_files is not None:
        data["affected_files"] = affected_files
    return json.dumps({"type": "plan", "data": data})


def _final_raw(**overrides) -> str:
    data = {
        "summary": "done",
        "files_written": [],
        "memory_updates": {},
    }
    data.update(overrides)
    return json.dumps({"type": "final", "data": data})


class TestRunPlan:
    def test_read_only_plan_success(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "read_file": DispatchResult(content="print(1)", was_truncated=False, ok=True),
        })
        orch = orch_factory(registry)
        plan = _plan_raw([{"action": "READ", "path": "a.py"}])

        assert orch.run_plan(plan) is True
        assert orch.state == Orchestrator.EXECUTING
        assert orch.written == []

        kinds = [e.kind for e in recorded_events]
        assert STEP_START in kinds
        assert kinds[-1] == STEP_DONE
        assert EXEC_STEP_FAILED not in kinds

    def test_delete_step_calls_delete_file(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "delete_file": DispatchResult(content="deleted notes.txt", was_truncated=False, ok=True),
        })
        orch = orch_factory(registry)
        orch._written = ["notes.txt"]
        plan = _plan_raw([{"action": "DELETE", "path": "notes.txt"}])

        assert orch.run_plan(plan) is True
        assert orch.written == []
        assert registry.calls[0][0] == "delete_file"
        assert registry.calls[0][1]["path"] == "notes.txt"

    def test_write_py_file_triggers_compile_check(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "write_file": DispatchResult(content="", was_truncated=False, ok=True),
            "compile_check": DispatchResult(
                content=json.dumps({"all_ok": True, "results": [{"path": "a.py", "ok": True}]}),
                was_truncated=False, ok=True,
            ),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [{"action": "WRITE", "path": "a.py", "content": "print(1)"}],
            affected_files=["a.py"],
        )

        assert orch.run_plan(plan) is True
        assert orch.written == ["a.py"]
        assert any(name == "compile_check" for name, _, _ in registry.calls)

    def test_missing_read_is_skipped_and_later_steps_run(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "read_file": [
                DispatchResult(content="file not found: config/config.json", was_truncated=False, ok=False),
                DispatchResult(content="print(1)", was_truncated=False, ok=True),
            ],
        })
        orch = orch_factory(registry)
        plan = _plan_raw([
            {"action": "READ", "path": "config/config.json"},
            {"action": "READ", "path": "a.py"},
        ])

        assert orch.run_plan(plan) is True
        assert orch.state == Orchestrator.EXECUTING
        assert len(registry.calls) == 2

        done = [e for e in recorded_events if e.kind == STEP_DONE]
        assert done[0].data["status"] == "skipped"
        assert done[1].data["status"] == "ok"
        failed = [e for e in recorded_events if e.kind == EXEC_STEP_FAILED]
        assert len(failed) == 1
        assert failed[0].data["path"] == "config/config.json"

    def test_missing_read_errno_message_is_skipped(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "read_file": DispatchResult(
                content="[Errno 2] No such file or directory: 'C:\\\\dev\\\\artemis\\\\config\\\\config.json'",
                was_truncated=False, ok=False,
            ),
        })
        orch = orch_factory(registry)
        plan = _plan_raw([{"action": "READ", "path": "config/config.json"}])

        assert orch.run_plan(plan) is True
        assert orch.state == Orchestrator.EXECUTING
        done = [e for e in recorded_events if e.kind == STEP_DONE]
        assert done[0].data["status"] == "skipped"

    def test_read_sandbox_escape_is_skipped_without_permission(self, orch_factory, recorded_events):
        # Without permission_asker, sandbox escapes become permission-denied skips
        # so later READs still run (same observational path as missing files).
        registry = FakeRegistry({
            "read_file": [
                DispatchResult(
                    content="Path '../secret' escapes project root",
                    was_truncated=False, ok=False,
                ),
                DispatchResult(content="print(1)", was_truncated=False, ok=True),
            ],
        })
        orch = orch_factory(registry)
        plan = _plan_raw([
            {"action": "READ", "path": "../secret"},
            {"action": "READ", "path": "a.py"},
        ])

        assert orch.run_plan(plan) is True
        assert orch.state == Orchestrator.EXECUTING
        assert len(registry.calls) == 2
        done = [e for e in recorded_events if e.kind == STEP_DONE]
        assert done[0].data["status"] == "skipped"
        assert done[1].data["status"] == "ok"

    def test_read_real_io_failure_stops_execution(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "read_file": DispatchResult(
                content="PermissionError: access denied by OS",
                was_truncated=False, ok=False,
            ),
        })
        orch = orch_factory(registry)
        plan = _plan_raw([
            {"action": "READ", "path": "locked.py"},
            {"action": "READ", "path": "a.py"},
        ])

        assert orch.run_plan(plan) is False
        assert orch.state == Orchestrator.FAILED
        assert len(registry.calls) == 1
        done = [e for e in recorded_events if e.kind == STEP_DONE]
        assert done[0].data["status"] == "failed"

    def test_write_step_failure_stops_execution(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "write_file": DispatchResult(content="disk full", was_truncated=False, ok=False),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [{"action": "WRITE", "path": "a.py", "content": "print(1)"}],
            affected_files=["a.py"],
        )

        assert orch.run_plan(plan) is False
        assert orch.state == Orchestrator.FAILED
        assert not any(name == "compile_check" for name, _, _ in registry.calls)

        failed = [e for e in recorded_events if e.kind == EXEC_STEP_FAILED]
        assert len(failed) == 1
        assert failed[0].data["reason"] == "disk full"

    def test_invalid_plan_json_aborts(self, orch_factory, recorded_events):
        orch = orch_factory(FakeRegistry({}))

        assert orch.run_plan("not json") is False
        assert orch.state == Orchestrator.ABORTED
        assert any(e.kind == ERROR for e in recorded_events)

    def test_run_plan_noop_when_not_executing(self, orch_factory):
        orch = orch_factory(FakeRegistry({}))
        orch._state = Orchestrator.FAILED
        assert orch.run_plan(_plan_raw([{"action": "READ", "path": "a.py"}])) is False


class TestComplete:
    def test_complete_success(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [{"action": "WRITE", "path": "notes.txt", "content": "hi"}],
            affected_files=["notes.txt"],
        )
        assert orch.run_plan(plan) is True

        final = _final_raw(files_written=["notes.txt"])
        assert orch.complete(final) is True
        assert orch.state == Orchestrator.COMPLETED

        session_end = [e for e in recorded_events if e.kind == SESSION_END]
        assert len(session_end) == 1
        assert session_end[0].data["files_written"] == ["notes.txt"]

    def test_complete_rejects_files_written_mismatch(self, orch_factory, recorded_events):
        registry = FakeRegistry({
            "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [{"action": "WRITE", "path": "notes.txt", "content": "hi"}],
            affected_files=["notes.txt"],
        )
        assert orch.run_plan(plan) is True

        # final claims nothing was written, but notes.txt actually was
        final = _final_raw(files_written=[])
        assert orch.complete(final) is False
        # stays EXECUTING (not terminal) — a corrected final_raw can still be
        # retried via complete() again; see agent/runner.py's repair loop
        assert orch.state == Orchestrator.EXECUTING
        assert any(e.kind == ERROR for e in recorded_events)

    def test_complete_can_be_retried_after_a_rejected_final(self, orch_factory):
        registry = FakeRegistry({
            "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [{"action": "WRITE", "path": "notes.txt", "content": "hi"}],
            affected_files=["notes.txt"],
        )
        assert orch.run_plan(plan) is True

        assert orch.complete(_final_raw(files_written=[])) is False
        assert orch.state == Orchestrator.EXECUTING

        # corrected final_raw — retry succeeds
        assert orch.complete(_final_raw(files_written=["notes.txt"])) is True
        assert orch.state == Orchestrator.COMPLETED

    def test_abort_after_repeated_rejection_is_terminal(self, orch_factory, recorded_events):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan(_plan_raw([])) is True
        assert orch.complete(_final_raw(files_written=["ghost.txt"])) is False
        assert orch.state == Orchestrator.EXECUTING

        orch.abort("repair retries exhausted")

        assert orch.state == Orchestrator.ABORTED
        # complete() is now a no-op — the run is over
        assert orch.complete(_final_raw()) is False
        assert orch.state == Orchestrator.ABORTED

    def test_abort_is_idempotent_and_noop_when_not_executing(self, orch_factory, recorded_events):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan(_plan_raw([])) is True
        assert orch.complete(_final_raw()) is True
        assert orch.state == Orchestrator.COMPLETED

        error_count_before = sum(1 for e in recorded_events if e.kind == ERROR)
        orch.abort("too late")  # already COMPLETED — must not downgrade the state
        assert orch.state == Orchestrator.COMPLETED
        assert sum(1 for e in recorded_events if e.kind == ERROR) == error_count_before

    def test_second_complete_call_returns_false(self, orch_factory):
        registry = FakeRegistry({})
        orch = orch_factory(registry)
        assert orch.run_plan(_plan_raw([], memory_update_needed=False)) is True
        assert orch.complete(_final_raw()) is True
        assert orch.complete(_final_raw()) is False

    def test_plan_stores_memory_update_needed_flag(self, orch_factory):
        orch = orch_factory(FakeRegistry({}))
        assert orch.memory_update_needed is False
        assert orch.run_plan(_plan_raw([], memory_update_needed=True)) is True
        assert orch.memory_update_needed is True

    def test_memory_update_written_to_disk(self, orch_factory, tmp_root):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan(_plan_raw([])) is True

        final = _final_raw(memory_updates={"session.md": "remember this"})
        assert orch.complete(final) is True
        assert orch._memory.read_file("session.md") == "remember this"

    def test_memory_update_to_disallowed_file_fails_run(self, orch_factory, recorded_events):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan(_plan_raw([])) is True

        final = _final_raw(memory_updates={"forbidden.txt": "x"})
        assert orch.complete(final) is False
        assert orch.state == Orchestrator.FAILED
        assert any(e.kind == ERROR for e in recorded_events)


class TestResume:
    def test_resume_from_failed_returns_to_executing_and_preserves_written(self, orch_factory):
        registry = FakeRegistry({
            "write_file": [
                DispatchResult(content="", was_truncated=False, ok=True),
                DispatchResult(content="disk full", was_truncated=False, ok=False),
            ],
            "compile_check": DispatchResult(
                content=json.dumps({"all_ok": True, "results": [{"path": "a.py", "ok": True}]}),
                was_truncated=False, ok=True,
            ),
        })
        orch = orch_factory(registry)
        plan = _plan_raw(
            [
                {"action": "WRITE", "path": "a.py", "content": "print(1)"},
                {"action": "WRITE", "path": "b.py", "content": "print(2)"},
            ],
            affected_files=["a.py", "b.py"],
        )
        assert orch.run_plan(plan) is False
        assert orch.state == Orchestrator.FAILED
        assert orch.written == ["a.py"]  # first WRITE succeeded before the second failed

        orch.resume()

        assert orch.state == Orchestrator.EXECUTING
        assert orch.written == ["a.py"]  # not lost by resume()

        # a recovery "plan" can now be ingested on the same instance
        recovery = _plan_raw([], affected_files=None)
        assert orch.run_plan(recovery) is True
        assert orch.state == Orchestrator.EXECUTING

    def test_resume_from_aborted_returns_to_executing(self, orch_factory):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan("not json") is False
        assert orch.state == Orchestrator.ABORTED

        orch.resume()
        assert orch.state == Orchestrator.EXECUTING

    def test_resume_is_noop_when_executing_or_completed(self, orch_factory):
        orch = orch_factory(FakeRegistry({}))
        assert orch.run_plan(_plan_raw([])) is True
        assert orch.state == Orchestrator.EXECUTING
        orch.resume()
        assert orch.state == Orchestrator.EXECUTING

        assert orch.complete(_final_raw()) is True
        assert orch.state == Orchestrator.COMPLETED
        orch.resume()
        assert orch.state == Orchestrator.COMPLETED
