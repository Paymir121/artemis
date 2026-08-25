"""Confirms Phase-1 plan messages actually carry the discovered MCP tool
list end-to-end through run_agent() — the exact gap
tests/agent/test_battle_session.py doesn't cover, because that test fakes
chat() by prompt substring instead of inspecting what was actually sent."""

import dataclasses
import json
import sys

import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus

_FAKE_SERVER = r"""
import sys, json
def respond(id_, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": id_, "result": result}) + "\n")
    sys.stdout.flush()
while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    method = req.get("method", "")
    if method == "tools/list":
        respond(req["id"], {"tools": [{"name": "kb_ping", "description": "ping the kb"}]})
    else:
        respond(req["id"], {"protocolVersion": "2024-11-05"})
"""


def test_plan_prompt_carries_discovered_mcp_tool_list(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")

    mcp_script = tmp_path / "fake_mcp.py"
    mcp_script.write_text(_FAKE_SERVER, encoding="utf-8")

    snap = ConfigManager(path=tmp_path / "cfg.json").load_snapshot()
    cfg = dataclasses.replace(
        snap,
        mcp_servers=({"name": "kb", "enabled": True, "command": [sys.executable, str(mcp_script)]},),
        context_layers_enabled=False,
    )

    calls = []

    def fake_chat(messages, **_kwargs):
        user = messages[-1]["content"]
        calls.append(user)
        if "JSON plan" in user:
            return json.dumps({"type": "plan", "data": {"steps": [], "memory_update_needed": False}})
        return json.dumps({
            "type": "final",
            "data": {"summary": "ok", "files_written": [], "memory_updates": {}},
        })

    monkeypatch.setattr(runner, "chat", fake_chat)

    assert runner.run_agent("do nothing", root, cfg, EventBus()) is True

    plan_call = next(c for c in calls if "Respond with the JSON plan." in c)
    assert "Available MCP tools" in plan_call
    assert "kb_ping" in plan_call

    final_call = next(c for c in calls if "Respond with the JSON final response." in c)
    assert "Available MCP tools" not in final_call  # Phase 3 deliberately doesn't get it
