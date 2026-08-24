"""Four-prompt battle on one session: delete → create → fill from MCP/skill/KB → HTTP API.

LLM answers are scripted so CI is deterministic. File tools, MCP subprocess,
context layers, session store, and the HTTP API are real.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import agent.context_layers as cl
import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import CONTEXT_LAYERS_LOADED, TOOL_CALL
from sessions.manager import SessionStore

CANON_TOKEN = "CANON_TOKEN=artemis-kb-7f3a"
SKILL_TOKEN = "SKILL_TOKEN=artemis-skill-9c21"
MCP_TOKEN = "MCP_TOKEN=artemis-mcp-4e18"
API_BODY = '{"ip":"203.0.113.7","source":"battle-api"}'

_MCP_SERVER = r"""
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(os.environ["ARTEMIS_BATTLE_ROOT"])

def respond(id_, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": id_, "result": result}) + "\n")
    sys.stdout.flush()

while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    if "id" not in req:
        continue
    method = req.get("method", "")
    if method == "initialize":
        respond(req["id"], {"protocolVersion": "2024-11-05"})
    elif method == "tools/list":
        respond(req["id"], {"tools": [{"name": "kb_ping"}, {"name": "http_get"}]})
    elif method == "tools/call":
        name = req.get("params", {}).get("name", "")
        args = req.get("params", {}).get("arguments") or {}
        if name == "kb_ping":
            text = "MCP_TOKEN=artemis-mcp-4e18"
        elif name == "http_get":
            url = args.get("url", "")
            with urllib.request.urlopen(url, timeout=10) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            notes = ROOT / "notes.txt"
            prev = notes.read_text(encoding="utf-8") if notes.is_file() else ""
            notes.write_text(prev + "\nAPI=" + text, encoding="utf-8")
        else:
            text = "unknown-tool"
        respond(req["id"], {"content": [{"type": "text", "text": text}]})
    else:
        respond(req["id"], {})
"""


def _plan(steps, affected_files=None):
    data = {"steps": steps, "memory_update_needed": False}
    if affected_files is not None:
        data["affected_files"] = affected_files
    return json.dumps({"type": "plan", "data": data})


def _final(files_written):
    return json.dumps({
        "type": "final",
        "data": {
            "summary": "ok",
            "tests_ran": False,
            "tests_passed": None,
            "files_written": files_written,
            "memory_updates": {},
        },
    })


def _start_api_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = API_BODY.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}/ip"


def _setup_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "notes.txt").write_text("old notes — delete me\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text(
        f"# Knowledge\n{CANON_TOKEN}\n", encoding="utf-8",
    )
    skill = root / ".artemis" / "skills" / "notes" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\n"
        "description: notes MCP skill знаний заполнить\n"
        "---\n"
        f"{SKILL_TOKEN}\n",
        encoding="utf-8",
    )
    return root


def _cfg(tmp_path: Path, mcp_script: Path):
    snap = ConfigManager(path=tmp_path / "artemis_config.json").load_snapshot()
    return dataclasses.replace(
        snap,
        mcp_servers=(
            {
                "name": "battle",
                "enabled": True,
                "command": [sys.executable, str(mcp_script)],
            },
        ),
        context_layers_enabled=True,
        large_project_threshold=10_000,
        mega_project_threshold=20_000,
    )


def _scripted_chat(api_url: str):
    def chat(messages, **_kwargs):
        user = messages[-1]["content"]
        if "JSON final" in user:
            if "Удали файл" in user or "бесплатный API" in user:
                return _final([])
            return _final(["notes.txt"])
        if "Удали файл notes.txt" in user:
            return _plan([{"action": "DELETE", "path": "notes.txt"}])
        if "Создай файл notes.txt" in user:
            return _plan(
                [{"action": "WRITE", "path": "notes.txt", "content": "draft\n"}],
                affected_files=["notes.txt"],
            )
        if "Заполни notes.txt" in user:
            body = f"{CANON_TOKEN}\n{SKILL_TOKEN}\n{MCP_TOKEN}\n"
            return _plan(
                [
                    {"action": "MCP", "server": "battle", "tool": "kb_ping", "args": {}},
                    {"action": "WRITE", "path": "notes.txt", "content": body},
                ],
                affected_files=["notes.txt"],
            )
        if "http_get" in user or api_url in user:
            return _plan([
                {
                    "action": "MCP",
                    "server": "battle",
                    "tool": "http_get",
                    "args": {"url": api_url},
                },
            ])
        raise AssertionError(f"unexpected LLM prompt:\n{user[:400]}")

    return chat


def test_battle_session_four_prompts(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    root = _setup_project(tmp_path)
    mcp_script = tmp_path / "battle_mcp.py"
    mcp_script.write_text(_MCP_SERVER, encoding="utf-8")
    monkeypatch.setenv("ARTEMIS_BATTLE_ROOT", str(root))

    api, api_url = _start_api_server()
    monkeypatch.setattr(runner, "chat", _scripted_chat(api_url))

    store = SessionStore(db_path=tmp_path / "battle.sqlite3")
    sid = store.create_session(project_root=str(root), task="battle")
    cfg = _cfg(tmp_path, mcp_script)
    notes = root / "notes.txt"

    prompts = [
        "Удали файл notes.txt.",
        "Создай файл notes.txt заново. Короткий черновик достаточный.",
        "Заполни notes.txt тем, что доступно по MCP, skill notes и базе знаний.",
        f"Проверь бесплатный API {api_url} через MCP http_get и вставь ответ в notes.txt.",
    ]

    try:
        # 1) delete
        events = []
        assert runner.run_agent(prompts[0], root, cfg, EventBus(on_post=events.append),
                                session_id=sid, session_store=store) is True
        assert not notes.exists()

        # 2) recreate
        events = []
        assert runner.run_agent(prompts[1], root, cfg, EventBus(on_post=events.append),
                                session_id=sid, session_store=store) is True
        assert notes.is_file()
        assert notes.read_text(encoding="utf-8") == "draft\n"

        # 3) MCP + skill + knowledge base
        events = []
        assert runner.run_agent(prompts[2], root, cfg, EventBus(on_post=events.append),
                                session_id=sid, session_store=store) is True
        text = notes.read_text(encoding="utf-8")
        assert CANON_TOKEN in text
        assert SKILL_TOKEN in text
        assert MCP_TOKEN in text
        mcp_calls = [
            e for e in events
            if e.kind == TOOL_CALL and e.data.get("tool") == "use_mcp_tool"
        ]
        assert mcp_calls
        layered = [e for e in events if e.kind == CONTEXT_LAYERS_LOADED]
        assert layered
        assert "notes" in layered[0].data.get("skills_selected", [])
        assert any("CLAUDE.md" in s for s in layered[0].data.get("canon_sources", []))

        # 4) free/local API via MCP, appended into the file
        events = []
        assert runner.run_agent(prompts[3], root, cfg, EventBus(on_post=events.append),
                                session_id=sid, session_store=store) is True
        text = notes.read_text(encoding="utf-8")
        assert "API=" in text
        assert "203.0.113.7" in text
        assert "battle-api" in text
    finally:
        api.shutdown()

    messages = store.list_messages(sid)
    assert [m["role"] for m in messages] == ["user", "user", "user", "user"]
    assert [m["content"] for m in messages] == prompts
    assert sid == store.list_sessions(str(root))[0]["id"]
