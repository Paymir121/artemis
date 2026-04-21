from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox, PathSandboxError


def read_file(path: str, sandbox: PathSandbox, budget: ContextBudget) -> DispatchResult:
    try:
        resolved = sandbox.validate(path)
    except PathSandboxError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)

    try:
        raw = resolved.read_bytes()
    except OSError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)

    text = raw.decode("utf-8", errors="replace")
    content, was_truncated = budget.consume(text)
    return DispatchResult(content=content, was_truncated=was_truncated, ok=True)
