"""
MCP (Model Context Protocol) client — STDIO transport.
Starts an MCP server subprocess and communicates via JSON-RPC over stdin/stdout.
"""

import json
import subprocess
import threading
from typing import Any


class McpError(Exception):
    pass


class McpClient:
    def __init__(self, server_cfg: dict) -> None:
        self._name    = server_cfg.get("name", "mcp")
        self._command = server_cfg.get("command", [])
        self._env     = server_cfg.get("env", {})
        self._proc: subprocess.Popen | None = None
        self._lock    = threading.Lock()
        self._seq     = 0

    # ── Lifecycle ──────────────────────────────────────────────────────────

    def __enter__(self) -> "McpClient":
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def start(self) -> None:
        if not self._command:
            raise McpError(f"MCP server '{self._name}' has no command configured")
        import os
        env = {**os.environ, **self._env}
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
        )
        # MCP handshake: initialize
        self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities":    {},
            "clientInfo":      {"name": "artemis", "version": "0.1"},
        })

    def stop(self) -> None:
        if self._proc:
            try:
                self._proc.stdin.close()  # type: ignore[union-attr]
                self._proc.wait(timeout=5)
            except Exception:
                self._proc.kill()
            self._proc = None

    # ── Public API ─────────────────────────────────────────────────────────

    def list_tools(self) -> list[dict]:
        result = self._call("tools/list", {})
        return result.get("tools", [])

    def call_tool(self, tool_name: str, arguments: dict) -> str:
        result = self._call("tools/call", {"name": tool_name, "arguments": arguments})
        content = result.get("content", [])
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(item.get("text", ""))
                else:
                    parts.append(json.dumps(item))
            else:
                parts.append(str(item))
        return "\n".join(parts)

    # ── JSON-RPC over STDIO ────────────────────────────────────────────────

    def _call(self, method: str, params: dict) -> dict:
        if self._proc is None:
            raise McpError("MCP client not started")

        with self._lock:
            self._seq += 1
            msg_id = self._seq
            payload = json.dumps({
                "jsonrpc": "2.0",
                "id":      msg_id,
                "method":  method,
                "params":  params,
            })
            try:
                self._proc.stdin.write(payload + "\n")  # type: ignore[union-attr]
                self._proc.stdin.flush()                # type: ignore[union-attr]
                raw = self._proc.stdout.readline()      # type: ignore[union-attr]
            except (BrokenPipeError, OSError) as e:
                raise McpError(f"MCP I/O error for '{self._name}': {e}") from e

        if not raw:
            raise McpError(f"MCP server '{self._name}' closed connection")

        try:
            resp = json.loads(raw)
        except json.JSONDecodeError as e:
            raise McpError(f"MCP invalid JSON from '{self._name}': {e}") from e

        if "error" in resp:
            raise McpError(f"MCP error from '{self._name}': {resp['error']}")

        return resp.get("result", {})
