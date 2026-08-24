"""
MCP (Model Context Protocol) client — STDIO transport.
Starts an MCP server subprocess and communicates via JSON-RPC over stdin/stdout.
"""

import json
import queue
import subprocess
import threading
from typing import Any

_DEFAULT_INIT_TIMEOUT = 10.0
_DEFAULT_CALL_TIMEOUT = 30.0


class McpError(Exception):
    pass


class McpClient:
    def __init__(
        self,
        server_cfg: dict,
        init_timeout: float = _DEFAULT_INIT_TIMEOUT,
        call_timeout: float = _DEFAULT_CALL_TIMEOUT,
    ) -> None:
        self._name    = server_cfg.get("name", "mcp")
        self._command = server_cfg.get("command", [])
        self._env     = server_cfg.get("env", {})
        self._init_timeout = init_timeout
        self._call_timeout = call_timeout
        self._proc: subprocess.Popen | None = None
        self._lock    = threading.Lock()
        self._seq     = 0
        # Populated by a background reader thread so _call() can wait on a
        # queue with a timeout — stdout.readline() itself has no timeout.
        self._out_queue: "queue.Queue[str | None]" = queue.Queue()
        self._reader: threading.Thread | None = None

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
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        # MCP handshake: initialize
        self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities":    {},
            "clientInfo":      {"name": "artemis", "version": "0.1"},
        }, timeout=self._init_timeout)

    def stop(self) -> None:
        if self._proc:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=5)
            except Exception:
                self._kill()
            self._proc = None
        self._reader = None

    def _kill(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass

    def _read_loop(self) -> None:
        """Runs in a background thread: pushes every stdout line onto the
        queue so _call() can wait on it with a real timeout. A None sentinel
        marks stdout closing (process exited or was killed)."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                self._out_queue.put(line)
        except Exception:
            pass
        finally:
            self._out_queue.put(None)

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

    def _call(self, method: str, params: dict, timeout: float | None = None) -> dict:
        if self._proc is None:
            raise McpError("MCP client not started")
        effective_timeout = self._call_timeout if timeout is None else timeout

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
            except (BrokenPipeError, OSError) as e:
                raise McpError(f"MCP I/O error for '{self._name}': {e}") from e

            try:
                raw = self._out_queue.get(timeout=effective_timeout)
            except queue.Empty:
                # Kill rather than let it keep running: a response that
                # arrives after we've given up would otherwise be read as
                # the reply to the *next* call on this same connection.
                self._kill()
                raise McpError(
                    f"MCP server '{self._name}' timed out after {effective_timeout}s "
                    f"waiting for a response to '{method}'"
                )

        if raw is None:
            raise McpError(f"MCP server '{self._name}' closed connection")

        try:
            resp = json.loads(raw)
        except json.JSONDecodeError as e:
            raise McpError(f"MCP invalid JSON from '{self._name}': {e}") from e

        if "error" in resp:
            raise McpError(f"MCP error from '{self._name}': {resp['error']}")

        return resp.get("result", {})
