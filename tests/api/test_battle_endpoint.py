import api.battle as battle


async def test_battle_prepare_seeds_isolated_workspace(tmp_path, monkeypatch):
    root = tmp_path / "battle"
    monkeypatch.setattr(battle, "BATTLE_DIR", root)

    result = await battle.battle_prepare()

    assert result["project_root"] == str(root)
    assert (root / "notes.txt").read_text(encoding="utf-8").startswith("old notes")
    assert "CANON_TOKEN" in (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert (root / ".artemis" / "skills" / "notes" / "SKILL.md").is_file()
    assert len(result["prompts"]) == 4
    assert "Удали файл notes.txt" in result["prompts"][0]
    assert "kb_ping" in result["prompts"][2]
    assert result["api_url"] == battle.BATTLE_PUBLIC_API_URL
    assert "thecatapi.com" in result["prompts"][3]
    assert "images/search" in result["prompts"][3]


async def test_battle_api_returns_json():
    result = await battle.battle_api()
    assert result["source"] == "battle-api"
    assert result["ip"]


def test_apply_battle_run_config_isolates_mcp(tmp_path, monkeypatch):
    import dataclasses
    import sys

    from config.manager import ConfigManager

    root = tmp_path / "battle"
    root.mkdir()
    monkeypatch.setattr(battle, "BATTLE_DIR", root)
    snap = ConfigManager(path=tmp_path / "cfg.json").load_snapshot()
    snap = dataclasses.replace(
        snap,
        mcp_servers=({"name": "other", "command": ["npx"], "enabled": True},),
        permissions_always_allow=(),
    )

    cfg = battle.apply_battle_run_config(snap, root)

    assert len(cfg.mcp_servers) == 1
    server = cfg.mcp_servers[0]
    assert server["name"] == "battle"
    assert server["command"] == [sys.executable, str(battle.BATTLE_MCP_SCRIPT)]
    assert server["env"]["ARTEMIS_BATTLE_ROOT"] == str(root.resolve())
    assert {"action": "MCP", "server": "battle", "tool": "*"} in cfg.permissions_always_allow


def test_apply_battle_run_config_skips_other_roots(tmp_path, monkeypatch):
    import dataclasses

    from config.manager import ConfigManager

    monkeypatch.setattr(battle, "BATTLE_DIR", tmp_path / "battle")
    other = tmp_path / "other"
    other.mkdir()
    snap = ConfigManager(path=tmp_path / "cfg.json").load_snapshot()
    original = snap.mcp_servers
    assert battle.apply_battle_run_config(snap, other).mcp_servers == original
