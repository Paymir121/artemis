import os

from core.dispatch_result import DispatchResult
from core.path_sandbox import PathSandbox, PathSandboxError


def write_file(path: str, content: str, sandbox: PathSandbox) -> DispatchResult:
    try:
        resolved = sandbox.validate(path, write=True)
    except PathSandboxError as e:
        resolved = sandbox.permitted_write(path)
        if resolved is None:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)

    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        tmp = resolved.with_suffix(resolved.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, resolved)
    except OSError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)

    return DispatchResult(content=f"wrote {path}", was_truncated=False, ok=True)
