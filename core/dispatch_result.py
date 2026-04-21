from dataclasses import dataclass, field


@dataclass
class DispatchResult:
    content: str
    was_truncated: bool
    ok: bool = True
