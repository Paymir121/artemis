from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox, PathSandboxError

from tools.mcp_pool import McpConnectionPool
from tools.read_file import read_file
from tools.write_file import write_file
from tools.delete_file import delete_file
from tools.compile_check import compile_check

STAGE_PERMISSIONS: dict[str, set[str]] = {
    "EXECUTION": {"read_file", "write_file", "delete_file", "compile_check", "use_mcp_tool"},
    "VALIDATION": {"compile_check"},
}


class ToolRegistry:
    def __init__(
        self,
        mcp_servers: list[dict] | None = None,
        mcp_init_timeout: float = 10.0,
        mcp_call_timeout: float = 30.0,
        read_cache: dict[str, str] | None = None,
    ) -> None:
        self._mcp_servers = {s["name"]: s for s in (mcp_servers or []) if s.get("enabled", True)}
        self._mcp_pool = McpConnectionPool(
            self._mcp_servers, init_timeout=mcp_init_timeout, call_timeout=mcp_call_timeout,
        )
        # Populated during Phase 0 context assembly (agent/runner.py) with
        # files already read once for the LLM's context — an explicit READ
        # step for the same path is served from here instead of hitting disk
        # again. Keyed by resolved absolute path (str).
        self._read_cache = read_cache if read_cache is not None else {}

    def close(self) -> None:
        """Stop any MCP subprocess opened during this run's lifetime."""
        self._mcp_pool.close()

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
            cached = self._cached_content(args["path"], sandbox)
            if cached is not None:
                content, was_truncated = budget.consume(cached)
                return DispatchResult(content=content, was_truncated=was_truncated, ok=True)
            return read_file(path=args["path"], sandbox=sandbox, budget=budget)
        if name == "write_file":
            return write_file(path=args["path"], content=args["content"], sandbox=sandbox)
        if name == "delete_file":
            return delete_file(path=args["path"], sandbox=sandbox)
        if name == "compile_check":
            return compile_check(paths=args["paths"], sandbox=sandbox)
        if name == "use_mcp_tool":
            return self._dispatch_mcp(args)

        return DispatchResult(
            content=f"unknown tool '{name}'",
            was_truncated=False,
            ok=False,
        )

    def _cached_content(self, path: str, sandbox: PathSandbox) -> str | None:
        if not self._read_cache:
            return None
        try:
            resolved = sandbox.validate(path)
        except PathSandboxError:
            return None
        return self._read_cache.get(str(resolved))

    def _dispatch_mcp(self, args: dict) -> DispatchResult:
        from tools.mcp_client import McpError
        server_name = args.get("server", "")
        tool_name   = args.get("tool", "")
        tool_args   = args.get("args", {})

        if server_name not in self._mcp_servers:
            return DispatchResult(
                content=f"MCP server '{server_name}' not configured or disabled",
                was_truncated=False,
                ok=False,
            )
        try:
            # Reused across calls within this run — see tools/mcp_pool.py.
            client = self._mcp_pool.get(server_name)
            result = client.call_tool(tool_name, tool_args)
            return DispatchResult(content=result, was_truncated=False, ok=True)
        except McpError as e:
            return DispatchResult(content=str(e), was_truncated=False, ok=False)
