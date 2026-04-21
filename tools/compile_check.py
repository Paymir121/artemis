import json
import py_compile

from core.dispatch_result import DispatchResult
from core.path_sandbox import PathSandbox, PathSandboxError


def compile_check(paths: list[str], sandbox: PathSandbox) -> DispatchResult:
    py_paths = [p for p in paths if p.endswith(".py")]

    if not py_paths:
        payload = json.dumps({"all_ok": True, "results": []})
        return DispatchResult(content=payload, was_truncated=False, ok=True)

    results = []
    all_ok = True
    for path in py_paths:
        try:
            resolved = sandbox.validate(path)
        except PathSandboxError as e:
            results.append({"path": path, "ok": False, "error": str(e)})
            all_ok = False
            continue

        try:
            py_compile.compile(str(resolved), doraise=True)
            results.append({"path": path, "ok": True})
        except py_compile.PyCompileError as e:
            results.append({"path": path, "ok": False, "error": str(e)})
            all_ok = False

    payload = json.dumps({"all_ok": all_ok, "results": results})
    return DispatchResult(content=payload, was_truncated=False, ok=all_ok)
