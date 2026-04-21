from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox

from tools.read_file import read_file
from tools.write_file import write_file
from tools.compile_check import compile_check

STAGE_PERMISSIONS: dict[str, set[str]] = {
    "EXECUTION": {"read_file", "write_file", "compile_check", "use_mcp_tool"},
    "VALIDATION": {"compile_check"},
}


class ToolRegistry:
    def __init__(self, mcp_servers: list[dict] | None = None) -> None:
        self._mcp_servers = {s["name"]: s for s in (mcp_servers or []) if s.get("enabled", True)}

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
        if name == "use_mcp_tool":
            return self._dispatch_mcp(args)

        return DispatchResult(
            content=f"unknown tool '{name}'",
            was_truncated=False,
            ok=False,
        )

    def _dispatch_mcp(self, args: dict) -> DispatchResult:
        from tools.mcp_client import McpClient, McpError
        server_name = args.get("server", "")
        tool_name   = args.get("tool", "")
        tool_args   = args.get("args", {})

        cfg = self._mcp_servers.get(server_name)
        if not cfg:
            return DispatchResult(
                content=f"MCP server '{server_name}' not configured or disabled",
                was_truncated=False,
                ok=False,
            )
        try:
            with McpClient(cfg) as client:
                result = client.call_tool(tool_name, tool_args)
            return DispatchResult(content=result, was_truncated=False, ok=True)
        except McpError as e:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)
