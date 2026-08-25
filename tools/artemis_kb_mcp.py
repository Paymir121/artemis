"""STDIO MCP server for Artemis knowledge base (~/.artemis/vault).

Exposed as server name ``artemis-kb`` in config.json. Started as a subprocess
by ToolRegistry — not imported by the API process.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path


def _vault_root() -> Path:
    raw = os.environ.get("ARTEMIS_VAULT", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".artemis" / "vault"


def _respond(msg_id, result: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def _tool_text(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _read_index(max_bytes: int = 8000) -> str:
    path = _vault_root() / "INDEX.md"
    if not path.is_file():
        return "(INDEX missing — vault not initialized yet)"
    text = path.read_text(encoding="utf-8", errors="replace")
    data = text.encode("utf-8")
    if len(data) > max_bytes:
        return data[:max_bytes].decode("utf-8", errors="ignore") + "\n...(truncated)"
    return text


def _read_note(rel_path: str, max_bytes: int = 12000) -> str:
    rel = (rel_path or "").replace("\\", "/").strip().lstrip("/")
    if not rel or ".." in rel.split("/"):
        return "error: path must be relative inside vault (no ..)"
    root = _vault_root().resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return f"error: path escapes vault: {rel_path}"
    if not target.is_file():
        return f"error: not found: {rel_path}"
    data = target.read_bytes()
    if len(data) > max_bytes:
        return data[:max_bytes].decode("utf-8", errors="ignore") + "\n...(truncated)"
    return data.decode("utf-8", errors="replace")


def _slugify(text: str, max_len: int = 48) -> str:
    import re
    parts = [p for p in re.split(r"[^a-zA-Zа-яА-ЯёЁ0-9]+", (text or "").strip().lower()) if p]
    slug = "-".join(parts)[:max_len].strip("-")
    return slug or "note"


def _append_index_line(index_text: str, line: str) -> str:
    import re
    text = (index_text or "").rstrip() + "\n"
    text = re.sub(r"(?m)^-\s*\(empty[^\n]*\)\s*\n?", "", text)
    bullet = line if line.startswith("- ") else f"- {line}"
    lines = text.splitlines(keepends=True)
    insert_at = 0
    for i, raw in enumerate(lines):
        if raw.startswith("#"):
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("-"):
                j += 1
            insert_at = j
            break
    out = lines[:insert_at] + [bullet + "\n"] + lines[insert_at:]
    return "".join(out).rstrip() + "\n"


def _write_session(title: str, body: str) -> str:
    vault = _vault_root()
    sessions = vault / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    slug = _slugify(title)
    rel = f"sessions/{today}-{slug}.md"
    path = vault / rel
    note = (
        f"# {title.strip() or slug}\n\n"
        f"Date: {today}\n\n"
        f"{(body or '').strip() or '(empty body)'}\n"
    )
    path.write_text(note, encoding="utf-8")

    index_path = vault / "INDEX.md"
    old_index = index_path.read_text(encoding="utf-8") if index_path.is_file() else (
        "# Artemis knowledge index\n\nNewest first.\n\n"
    )
    link = f"- [{today}] {(title or slug)[:80]} — {rel}"
    index_path.write_text(_append_index_line(old_index, link), encoding="utf-8")
    return f"ok: wrote {rel} and updated INDEX.md"


def _tools_list() -> list[dict]:
    return [
        {
            "name": "kb_index",
            "description": "Read vault INDEX.md (newest session links first)",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "max_bytes": {"type": "integer", "description": "Optional cap (default 8000)"},
                },
            },
        },
        {
            "name": "kb_read",
            "description": "Read one vault note (path relative to vault root, e.g. sessions/2026-08-25-title.md)",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path inside vault"},
                    "max_bytes": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
        {
            "name": "kb_write_session",
            "description": "Write a session note under vault/sessions/ and prepend a line to INDEX.md",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "body": {"type": "string", "description": "Markdown body of the note"},
                },
                "required": ["title", "body"],
            },
        },
    ]


def _handle_call(name: str, args: dict) -> str:
    if name == "kb_index":
        cap = int(args.get("max_bytes") or 8000)
        return _read_index(max_bytes=max(200, cap))
    if name == "kb_read":
        return _read_note(str(args.get("path") or ""), max_bytes=int(args.get("max_bytes") or 12000))
    if name == "kb_write_session":
        return _write_session(str(args.get("title") or ""), str(args.get("body") or ""))
    return f"error: unknown tool {name!r}"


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
        msg_id = req["id"]
        method = req.get("method", "")
        if method == "initialize":
            _respond(msg_id, {"protocolVersion": "2024-11-05", "capabilities": {}})
        elif method == "tools/list":
            _respond(msg_id, {"tools": _tools_list()})
        elif method == "tools/call":
            params = req.get("params") or {}
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                arguments = {}
            text = _handle_call(tool_name, arguments)
            _respond(msg_id, _tool_text(text))
        else:
            _respond(msg_id, {})


if __name__ == "__main__":
    main()
