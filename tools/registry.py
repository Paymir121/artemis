from core.dispatch_result import DispatchResult
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox, PathSandboxError
from logger.logger import py_logger

from tools.mcp_pool import McpConnectionPool
from tools.read_file import read_file
from tools.write_file import write_file
from tools.delete_file import delete_file
from tools.compile_check import compile_check
from tools.run_command import run_command

STAGE_PERMISSIONS: dict[str, set[str]] = {
    "EXECUTION": {"read_file", "write_file", "delete_file", "compile_check", "use_mcp_tool", "run_command"},
    "VALIDATION": {"compile_check"},
}


def _stale_mcp_connection(err: BaseException) -> bool:
    msg = str(err).lower()
    return "closed connection" in msg or "i/o error" in msg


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
        # Populated lazily by discover_mcp_tools(); None until first called,
        # so a zero-server run never even builds an empty dict eagerly.
        self._discovered_mcp_tools: dict[str, list[dict]] | None = None

    def close(self) -> None:
        """Stop any MCP subprocess opened during this run's lifetime."""
        self._mcp_pool.close()

    def discover_mcp_tools(self) -> dict[str, list[dict]]:
        """List every tool each configured+enabled MCP server exposes, for
        the Phase-1 plan prompt (agent/runner.py's _describe_mcp_tools).

        Reuses this run's _mcp_pool — a server discovered here and later
        actually called during execution starts its subprocess only once.
        Cached after the first call (idempotent within a run). Empty dict,
        zero I/O, when no MCP servers are configured (the common case).

        A server that fails to start or answer tools/list is skipped, not
        raised — same soft-failure contract as _dispatch_mcp's McpError
        handling below, widened to OSError so a bad `command` (e.g. npx not
        on PATH) can't crash Phase 1 either.
        """
        if self._discovered_mcp_tools is not None:
            return self._discovered_mcp_tools
        if not self._mcp_servers:
            self._discovered_mcp_tools = {}
            return self._discovered_mcp_tools

        from tools.mcp_client import McpError
        discovered: dict[str, list[dict]] = {}
        for name in self._mcp_servers:
            try:
                client = self._mcp_pool.get(name)
                discovered[name] = client.list_tools()
            except (McpError, OSError) as e:
                py_logger.warning(f"MCP discovery skipped for server '{name}': {e}")
        self._discovered_mcp_tools = discovered
        return discovered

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
        if name == "run_command":
            return run_command(
                command=args["command"],
                sandbox=sandbox,
                budget=budget,
                cwd=args.get("cwd"),
                timeout=float(args.get("timeout", 60)),
            )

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
            resolved = sandbox.permitted_read(path)
            if resolved is None:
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
            if _stale_mcp_connection(e):
                try:
                    client = self._mcp_pool.get(server_name, restart=True)
                    result = client.call_tool(tool_name, tool_args)
                    return DispatchResult(content=result, was_truncated=False, ok=True)
                except McpError as retry_err:
                    e = retry_err
            return DispatchResult(content=str(e), was_truncated=False, ok=False)
