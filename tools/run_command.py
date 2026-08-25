"""Native shell-command tool. Not content-sandboxed — only cwd is constrained.

A command string can `cd ..`, use absolute paths, or delete anything the OS
user can delete. The interactive permission gate (and config always_allow)
is the real safety boundary, same as Claude Code's Bash tool.
"""

import subprocess
import sys

from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from core.path_sandbox import PathSandbox, PathSandboxError

_MAX_OUTPUT_BYTES = 1_048_576


def run_command(
    command: str,
    sandbox: PathSandbox,
    budget: ContextBudget,
    cwd: str | None = None,
    timeout: float = 60.0,
) -> DispatchResult:
    if cwd:
        try:
            workdir = sandbox.validate(cwd, write=False)
        except PathSandboxError as e:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)
    else:
        workdir = sandbox.root

    if sys.platform == "win32":
        shell_cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
        creationflags = subprocess.CREATE_NO_WINDOW
    else:
        shell_cmd = ["bash", "-c", command]
        creationflags = 0

    try:
        proc = subprocess.Popen(
            shell_cmd,
            cwd=str(workdir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
        try:
            raw, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return DispatchResult(
                content=f"command timed out after {timeout}s",
                was_truncated=False,
                ok=False,
            )
    except OSError as e:
        return DispatchResult(content=str(e), was_truncated=False, ok=False)

    hard_truncated = False
    if len(raw) > _MAX_OUTPUT_BYTES:
        raw = raw[:_MAX_OUTPUT_BYTES]
        hard_truncated = True
    text = raw.decode("utf-8", errors="replace")
    if hard_truncated:
        text += "\n<output truncated at 1MB>\n"
    content = f"exit_code={proc.returncode}\n{text}"
    content, was_truncated = budget.consume(content)
    # Nonzero exit is information for the final-summary LLM, not a tool failure.
    # ok=False is reserved for timeout / the shell interpreter not launching.
    return DispatchResult(content=content, was_truncated=was_truncated, ok=True)
