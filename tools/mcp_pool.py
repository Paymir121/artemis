"""
Reuses one McpClient (one subprocess + one JSON-RPC handshake) per server name
for the lifetime of a single agent run, instead of paying full process-spawn
and initialize() cost on every MCP tool call.
"""

from tools.mcp_client import McpClient, McpError


class McpConnectionPool:
    def __init__(
        self,
        servers: dict[str, dict],
        init_timeout: float = 10.0,
        call_timeout: float = 30.0,
    ) -> None:
        self._servers      = servers
        self._init_timeout = init_timeout
        self._call_timeout = call_timeout
        self._clients: dict[str, McpClient] = {}

    def get(self, server_name: str, *, restart: bool = False) -> McpClient:
        """Return the pooled client for server_name, starting it on first use."""
        if restart:
            self.drop(server_name)
        client = self._clients.get(server_name)
        if client is not None:
            return client

        cfg = self._servers.get(server_name)
        if cfg is None:
            raise McpError(f"MCP server '{server_name}' not configured or disabled")

        client = McpClient(cfg, init_timeout=self._init_timeout, call_timeout=self._call_timeout)
        client.start()
        self._clients[server_name] = client
        return client

    def drop(self, server_name: str) -> None:
        """Forget a dead subprocess so the next get() starts a new one."""
        client = self._clients.pop(server_name, None)
        if client is None:
            return
        try:
            client.stop()
        except Exception:
            pass

    def close(self) -> None:
        """Stop every subprocess opened during this run. Safe to call more than once."""
        for client in self._clients.values():
            try:
                client.stop()
            except Exception:
                pass
        self._clients.clear()
