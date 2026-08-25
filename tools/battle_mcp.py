"""STDIO MCP server for the isolated UI battle workspace.

Exposes kb_ping (token for the knowledge-base prompt) and http_get
(fetches a URL and appends the body to notes.txt). Must not live under
api/: launching `python api/battle_mcp.py` puts api/ on sys.path and
shadows stdlib `http` (api/http.py), so urllib.request crashes.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
import urllib.error
import urllib.request
from pathlib import Path

_UA = "Artemis-battle/0.1"


def _root() -> Path:
    return Path(os.environ["ARTEMIS_BATTLE_ROOT"])


def respond(id_, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": id_, "result": result}) + "\n")
    sys.stdout.flush()


def _http_get(url: str) -> str:
    if not url:
        return "http_get failed: missing url"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
        return f"http_get failed: {e}"
    notes = _root() / "notes.txt"
    prev = notes.read_text(encoding="utf-8") if notes.is_file() else ""
    notes.write_text(prev + "\nAPI=" + text, encoding="utf-8")
    return text


def _call_tool(name: str, args: dict) -> str:
    if name == "kb_ping":
        return "MCP_TOKEN=artemis-mcp-4e18"
    if name == "http_get":
        return _http_get(str(args.get("url") or ""))
    return "unknown-tool"


def main() -> None:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in req:
            continue
        method = req.get("method", "")
        try:
            if method == "initialize":
                respond(req["id"], {"protocolVersion": "2024-11-05"})
            elif method == "tools/list":
                respond(req["id"], {"tools": [{"name": "kb_ping"}, {"name": "http_get"}]})
            elif method == "tools/call":
                name = req.get("params", {}).get("name", "")
                args = req.get("params", {}).get("arguments") or {}
                text = _call_tool(name, args if isinstance(args, dict) else {})
                respond(req["id"], {"content": [{"type": "text", "text": text}]})
            else:
                respond(req["id"], {})
        except Exception:
            respond(req["id"], {
                "content": [{"type": "text", "text": traceback.format_exc()[-1500:]}],
            })


if __name__ == "__main__":
    main()
