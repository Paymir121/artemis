from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox

from tools.read_file import read_file
from tools.write_file import write_file
from tools.compile_check import compile_check

STAGE_PERMISSIONS: dict[str, set[str]] = {
    "EXECUTION": {"read_file", "write_file", "compile_check"},
    "VALIDATION": {"compile_check"},
}


class ToolRegistry:
    def dispatch(
        self,
        name: str,
        args: dict,
        sandbox: PathSandbox,
        stage: str,
        budget: ContextBudget,
    ) -> DispatchResult:
        allowed = STAGE_PERMISSIONS.get(stage, set())
        if name not in allowed:
            return DispatchResult(
                content=f"tool '{name}' not permitted in stage '{stage}'",
                was_truncated=False,
                ok=False,
            )

        if name == "read_file":
            return read_file(path=args["path"], sandbox=sandbox, budget=budget)
        if name == "write_file":
            return write_file(path=args["path"], content=args["content"], sandbox=sandbox)
        if name == "compile_check":
            return compile_check(paths=args["paths"], sandbox=sandbox)

        return DispatchResult(
            content=f"unknown tool '{name}'",
            was_truncated=False,
            ok=False,
        )
