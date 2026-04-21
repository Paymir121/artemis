from dataclasses import dataclass, field
from datetime import datetime, timezone


REASONING_SUMMARY  = "REASONING_SUMMARY"
TOOL_CALL          = "TOOL_CALL"
TOOL_RESULT        = "TOOL_RESULT"
CONTEXT_TRUNCATED  = "CONTEXT_TRUNCATED"
COMPILE_CHECK_DONE = "COMPILE_CHECK_DONE"
EXEC_STEP_FAILED   = "EXEC_STEP_FAILED"
ERROR              = "ERROR"
SESSION_END        = "SESSION_END"
STEP_START         = "STEP_START"
STEP_DONE          = "STEP_DONE"


@dataclass
class Event:
    kind: str
    data: dict = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
