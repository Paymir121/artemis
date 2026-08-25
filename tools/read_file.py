from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox, PathSandboxError
from core.permissions import is_sandbox_escape  # re-export for callers/tests


def is_absent_read(reason: str) -> bool:
    """True when a READ failed because the target is missing or not a file."""
    text = reason.lower()
    return (
        text.startswith("file not found:")
        or text.startswith("not a file:")
        or "no such file or directory" in text
        or "[errno 2]" in text
    )


def read_file(path: str, sandbox: PathSandbox, budget: ContextBudget) -> DispatchResult:
    try:
        resolved = sandbox.validate(path)
    except PathSandboxError as e:
        resolved = sandbox.permitted_read(path)
        if resolved is None:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)

    if not resolved.exists():
        return DispatchResult(content=f"file not found: {path}", was_truncated=False, ok=False)
    if not resolved.is_file():
        return DispatchResult(content=f"not a file: {path}", was_truncated=False, ok=False)

    try:
        raw = resolved.read_bytes()
    except OSError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)

    text = raw.decode("utf-8", errors="replace")
    content, was_truncated = budget.consume(text)
    return DispatchResult(content=content, was_truncated=was_truncated, ok=True)
