import json

import pytest

from agent import env_detect as ed


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(ed.Path, "home", lambda: h)
    monkeypatch.delenv("AGENT_TOOLKIT", raising=False)
    return h


def test_nothing_found_returns_empty(home):
    assert ed.detect_agent_environment() == {
        "canon_files": [], "skills_dirs": [], "mcp_servers": [], "used_toolkit": False, "found": [],
    }


def test_direct_candidates_claude_md_and_skills(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").write_text("canon", encoding="utf-8")
    (home / ".claude" / "skills").mkdir()

    result = ed.detect_agent_environment()
    assert result["canon_files"] == [str(home / ".claude" / "CLAUDE.md")]
    assert str(home / ".claude" / "skills") in result["skills_dirs"]
    assert result["used_toolkit"] is False


def test_multiple_distinct_skills_dirs_all_collected(home):
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".cursor" / "skills").mkdir(parents=True)
    (home / ".agents" / "skills").mkdir(parents=True)

    result = ed.detect_agent_environment()
    assert len(result["skills_dirs"]) == 3


def test_toolkit_json_user_canon_and_skills_machine(home):
    (home / ".claude").mkdir()
    canon = home / ".claude" / "CLAUDE.md"
    canon.write_text("canon", encoding="utf-8")
    skills_dir = home / ".claude" / "skills"
    skills_dir.mkdir()
    toolkit = home / ".claude" / "toolkit.json"
    toolkit.write_text(json.dumps({
        "toolkit": {
            "user_canon": str(canon),
            "skills": {"machine": str(skills_dir)},
        }
    }), encoding="utf-8")

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is True
    assert result["canon_files"] == [str(canon)]
    assert result["skills_dirs"] == [str(skills_dir)]
    assert str(toolkit) in result["found"]


def test_toolkit_json_with_no_usable_paths_falls_back_to_direct(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "toolkit.json").write_text(
        json.dumps({"toolkit": {"user_canon": "C:\\nope.md"}}), encoding="utf-8"
    )
    (home / ".claude" / "CLAUDE.md").write_text("canon", encoding="utf-8")

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is False
    assert result["canon_files"] == [str(home / ".claude" / "CLAUDE.md")]


def test_corrupt_toolkit_json_does_not_raise(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "toolkit.json").write_text("{not json", encoding="utf-8")
    (home / ".claude" / "CLAUDE.md").write_text("canon", encoding="utf-8")

    result = ed.detect_agent_environment()  # must not raise
    assert result["canon_files"] == [str(home / ".claude" / "CLAUDE.md")]


def test_agent_toolkit_env_var_overrides_default_location(tmp_path, home, monkeypatch):
    custom = tmp_path / "custom_toolkit.json"
    canon = tmp_path / "canon.md"
    canon.write_text("x", encoding="utf-8")
    custom.write_text(json.dumps({"user_canon": str(canon)}), encoding="utf-8")
    monkeypatch.setenv("AGENT_TOOLKIT", str(custom))

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is True
    assert result["canon_files"] == [str(canon)]


def test_toolkit_mcp_servers_mapping_detected(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "toolkit.json").write_text(json.dumps({
        "toolkit": {
            "mcp_servers": {
                "my-server": {"command": "npx", "args": ["-y", "@scope/server"], "env": {"X": "1"}},
            },
        },
    }), encoding="utf-8")

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is True
    assert result["mcp_servers"] == [
        {"name": "my-server", "command": ["npx", "-y", "@scope/server"], "env": {"X": "1"}, "enabled": True},
    ]
    assert "my-server" in result["found"]


def test_cursor_mcp_json_used_when_toolkit_has_no_mcp_servers(home):
    (home / ".claude").mkdir()
    canon = home / ".claude" / "CLAUDE.md"
    canon.write_text("canon", encoding="utf-8")
    (home / ".claude" / "toolkit.json").write_text(
        json.dumps({"toolkit": {"user_canon": str(canon)}}), encoding="utf-8",
    )
    (home / ".cursor").mkdir()
    (home / ".cursor" / "mcp.json").write_text(json.dumps({
        "mcpServers": {"cursor-srv": {"command": "npx", "args": ["-y", "@scope/cursor"]}},
    }), encoding="utf-8")

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is True
    assert result["mcp_servers"] == [
        {"name": "cursor-srv", "command": ["npx", "-y", "@scope/cursor"], "env": {}, "enabled": True},
    ]


def test_direct_candidates_also_pick_up_cursor_mcp_json(home):
    (home / ".cursor").mkdir()
    (home / ".cursor" / "mcp.json").write_text(json.dumps({
        "mcpServers": {"cursor-srv": {"command": "npx", "args": ["-y", "@scope/cursor"]}},
    }), encoding="utf-8")

    result = ed.detect_agent_environment()
    assert result["used_toolkit"] is False
    assert result["mcp_servers"][0]["name"] == "cursor-srv"


def test_malformed_cursor_mcp_json_does_not_raise(home):
    (home / ".cursor").mkdir()
    (home / ".cursor" / "mcp.json").write_text("{not json", encoding="utf-8")

    result = ed.detect_agent_environment()  # must not raise
    assert result["mcp_servers"] == []
