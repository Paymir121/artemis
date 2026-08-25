"""Integration tests for the built-in artemis-kb MCP server."""

import sys
from pathlib import Path

import pytest

from config.manager import ConfigManager, builtin_mcp_servers, builtin_mcp_spec
from tools.mcp_client import McpClient


def test_builtin_mcp_servers_includes_artemis_kb():
    names = {s["name"] for s in builtin_mcp_servers()}
    assert "artemis-kb" in names
    script = Path(builtin_mcp_spec("artemis-kb")["command"][-1])
    assert script.is_file()


def test_load_snapshot_merges_artemis_kb_even_with_user_servers(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        '{"mcp": {"servers": [{"name": "custom", "command": ["echo"], "enabled": true}]}}',
        encoding="utf-8",
    )
    snap = ConfigManager(path=cfg_path).load_snapshot()
    names = {s["name"] for s in snap.mcp_servers}
    assert "custom" in names
    assert "artemis-kb" in names
    assert "artemis-web" in names


def test_artemis_kb_mcp_lists_and_reads_index(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "INDEX.md").write_text("# Index\n\n- [2026-08-25] Test — sessions/x.md\n", encoding="utf-8")

    spec = dict(builtin_mcp_spec("artemis-kb"))
    spec["env"] = {"ARTEMIS_VAULT": str(vault)}

    client = McpClient(spec, init_timeout=5, call_timeout=5)
    try:
        client.start()
        tools = client.list_tools()
        tool_names = {t["name"] for t in tools}
        assert {"kb_index", "kb_read", "kb_write_session"} <= tool_names

        index_text = client.call_tool("kb_index", {})
        assert "Test" in index_text

        (vault / "sessions").mkdir()
        (vault / "sessions" / "x.md").write_text("# Note\n", encoding="utf-8")
        note = client.call_tool("kb_read", {"path": "sessions/x.md"})
        assert "# Note" in note
    finally:
        client.stop()


def test_artemis_kb_write_session_updates_index(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "INDEX.md").write_text("# Index\n\n", encoding="utf-8")

    spec = dict(builtin_mcp_spec("artemis-kb"))
    spec["env"] = {"ARTEMIS_VAULT": str(vault)}

    client = McpClient(spec, init_timeout=5, call_timeout=5)
    try:
        client.start()
        result = client.call_tool(
            "kb_write_session",
            {"title": "My session", "body": "Learned something."},
        )
        assert result.startswith("ok:")
        index = (vault / "INDEX.md").read_text(encoding="utf-8")
        assert "My session" in index
        session_files = list((vault / "sessions").glob("*.md"))
        assert len(session_files) == 1
        assert "Learned something." in session_files[0].read_text(encoding="utf-8")
    finally:
        client.stop()


def test_ensure_builtin_mcp_persists_to_config(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text('{"mcp": {"servers": []}}', encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)
    assert mgr.ensure_builtin_mcp() is True
    raw = mgr._read_file_or_empty()
    names = {s["name"] for s in raw["mcp"]["servers"]}
    assert "artemis-kb" in names
    assert "artemis-web" in names
    assert mgr.ensure_builtin_mcp() is False


def test_ensure_builtin_mcp_adds_web_when_kb_already_present(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        '{"mcp": {"servers": [{"name": "artemis-kb", "command": ["echo"], "enabled": true}]}}',
        encoding="utf-8",
    )
    mgr = ConfigManager(path=cfg_path)
    assert mgr.ensure_builtin_mcp() is True
    names = {s["name"] for s in mgr._read_file_or_empty()["mcp"]["servers"]}
    assert "artemis-kb" in names
    assert "artemis-web" in names
