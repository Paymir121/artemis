from core.dispatch_result import DispatchResult
from core.path_sandbox import PathSandbox, PathSandboxError


def delete_file(path: str, sandbox: PathSandbox) -> DispatchResult:
    try:
        resolved = sandbox.validate(path, write=True)
    except PathSandboxError as e:
        resolved = sandbox.permitted_write(path)
        if resolved is None:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)

    if resolved.is_dir():
        return DispatchResult(
            content=f"refusing to delete directory '{path}'",
            was_truncated=False, ok=False,
        )
    if not resolved.is_file():
        return DispatchResult(
            content=f"file not found: {path}",
            was_truncated=False, ok=False,
        )
    try:
        resolved.unlink()
    except OSError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)
    return DispatchResult(content=f"deleted {path}", was_truncated=False, ok=True)
