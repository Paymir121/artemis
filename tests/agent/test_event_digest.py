from agent.runner import _digest_events_for_final
from events.event_types import (
    Event, ERROR, EXEC_STEP_FAILED, LLM_CALL_START, STEP_DONE, TOOL_CALL, TOOL_RESULT,
)


def test_digest_keeps_read_excerpt_not_full_dump():
    blob = "class PathSandbox:\n    pass\n" + ("x" * 20_000)
    events = [
        Event(kind=LLM_CALL_START, data={"phase": "plan"}),
        Event(kind=TOOL_CALL, data={"tool": "read_file", "path": "core/path_sandbox.py"}),
        Event(kind=TOOL_RESULT, data={"content": blob, "truncated": False}),
        Event(kind=STEP_DONE, data={"index": 0, "action": "READ", "path": "core/path_sandbox.py", "status": "ok"}),
    ]
    digest = _digest_events_for_final(events)
    assert "## Files read" in digest
    assert "core/path_sandbox.py" in digest
    assert "class PathSandbox" in digest
    assert len(digest) < 8_000
    assert blob not in digest


def test_digest_keeps_errors_and_skips_llm_noise():
    events = [
        Event(kind=LLM_CALL_START, data={"phase": "final"}),
        Event(kind=ERROR, data={"message": "boom"}),
        Event(kind=TOOL_CALL, data={"tool": "write_file", "path": "a.py"}),
        Event(kind=TOOL_RESULT, data={"content": "ok"}),
    ]
    digest = _digest_events_for_final(events)
    assert "boom" in digest
    assert "write_file" in digest
    assert "LLM_CALL_START" not in digest
    assert digest.count("ok") >= 1


def test_digest_keeps_skipped_read_out_of_files_and_errors():
    events = [
        Event(kind=TOOL_CALL, data={"tool": "read_file", "path": "core/path_sandbox.py"}),
        Event(kind=TOOL_RESULT, data={"content": "class PathSandbox:\n    pass\n", "truncated": False}),
        Event(kind=STEP_DONE, data={"index": 0, "action": "READ", "path": "core/path_sandbox.py", "status": "ok"}),
        Event(kind=TOOL_CALL, data={"tool": "read_file", "path": "logger/py_logger.py"}),
        Event(kind=TOOL_RESULT, data={"content": "file not found: logger/py_logger.py", "truncated": False}),
        Event(kind=EXEC_STEP_FAILED, data={
            "action": "READ", "path": "logger/py_logger.py",
            "reason": "file not found: logger/py_logger.py",
        }),
        Event(kind=STEP_DONE, data={
            "index": 1, "action": "READ", "path": "logger/py_logger.py", "status": "skipped",
        }),
    ]
    digest = _digest_events_for_final(events)
    files_at = digest.index("## Files read")
    skipped_at = digest.index("## Skipped (guessed paths or not permitted, not defects)")
    assert files_at < skipped_at
    assert "class PathSandbox" in digest
    files_section = digest[files_at:skipped_at]
    assert "file not found" not in files_section
    assert "logger/py_logger.py" in digest[skipped_at:]
    assert "EXEC_STEP_FAILED" not in digest


def test_digest_write_failure_stays_in_errors():
    events = [
        Event(kind=TOOL_CALL, data={"tool": "write_file", "path": "a.py"}),
        Event(kind=TOOL_RESULT, data={"content": "disk full"}),
        Event(kind=EXEC_STEP_FAILED, data={"action": "WRITE", "path": "a.py", "reason": "disk full"}),
        Event(kind=STEP_DONE, data={"index": 0, "action": "WRITE", "path": "a.py", "status": "failed"}),
    ]
    digest = _digest_events_for_final(events)
    assert "disk full" in digest
    assert "EXEC_STEP_FAILED" in digest
