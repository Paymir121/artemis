from dataclasses import dataclass


@dataclass
class DispatchResult:
    content: str
    was_truncated: bool
    ok: bool = True
