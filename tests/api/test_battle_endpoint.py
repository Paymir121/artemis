import api.server as server


async def test_battle_prepare_seeds_isolated_workspace(tmp_path, monkeypatch):
    root = tmp_path / "battle"
    monkeypatch.setattr(server, "_battle_root", lambda: root)

    result = await server.battle_prepare()

    assert result["project_root"] == str(root)
    assert (root / "notes.txt").read_text(encoding="utf-8").startswith("old notes")
    assert "CANON_TOKEN" in (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert (root / ".artemis" / "skills" / "notes" / "SKILL.md").is_file()
    assert len(result["prompts"]) == 4
    assert "Удали файл notes.txt" in result["prompts"][0]


async def test_battle_api_returns_json():
    result = await server.battle_api()
    assert result["source"] == "battle-api"
    assert result["ip"]
