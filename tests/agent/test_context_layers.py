import dataclasses

import pytest

from agent import context_layers as cl
from config.manager import ConfigManager


def _cfg(tmp_path, **overrides):
    snap = ConfigManager(path=tmp_path / "config.json").load_snapshot()
    return dataclasses.replace(snap, **overrides) if overrides else snap


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(cl, "global_profile_dir", lambda: h / ".artemis")
    return h


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    return p


def _write_skill(path, description="", body="do the thing"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ndescription: {description}\n---\n{body}", encoding="utf-8")


class TestLoadCanon:
    def test_empty_when_nothing_present(self, tmp_path, home, project):
        assert cl.load_canon(project, _cfg(tmp_path)) == ""

    def test_reads_global_canon(self, tmp_path, home, project):
        (home / ".artemis").mkdir(parents=True)
        (home / ".artemis" / "ARTEMIS.md").write_text("Always use type hints.", encoding="utf-8")

        text = cl.load_canon(project, _cfg(tmp_path))
        assert "Always use type hints." in text
        assert "Глобальный канон" in text

    def test_prefers_dot_artemis_over_root_artemis_md(self, tmp_path, home, project):
        (project / ".artemis").mkdir()
        (project / ".artemis" / "ARTEMIS.md").write_text("nested-artemis", encoding="utf-8")
        (project / "ARTEMIS.md").write_text("root-artemis", encoding="utf-8")
        text = cl.load_canon(project, _cfg(tmp_path))
        assert "nested-artemis" in text
        assert "root-artemis" not in text

    def test_prefers_artemis_md_over_agents_and_claude(self, tmp_path, home, project):
        (project / "ARTEMIS.md").write_text("artemis-specific", encoding="utf-8")
        (project / "AGENTS.md").write_text("agents-generic", encoding="utf-8")

        text = cl.load_canon(project, _cfg(tmp_path))
        assert "artemis-specific" in text
        assert "agents-generic" not in text

    def test_falls_back_to_agents_md_then_claude_md(self, tmp_path, home, project):
        (project / "CLAUDE.md").write_text("claude-generic", encoding="utf-8")
        assert "claude-generic" in cl.load_canon(project, _cfg(tmp_path))

        (project / "AGENTS.md").write_text("agents-generic", encoding="utf-8")
        assert "agents-generic" in cl.load_canon(project, _cfg(tmp_path))

    def test_disabled_returns_empty(self, tmp_path, home, project):
        (home / ".artemis").mkdir(parents=True)
        (home / ".artemis" / "ARTEMIS.md").write_text("hello", encoding="utf-8")

        cfg = _cfg(tmp_path, context_layers_enabled=False)
        assert cl.load_canon(project, cfg) == ""

    def test_truncates_to_max_canon_bytes(self, tmp_path, home, project):
        (home / ".artemis").mkdir(parents=True)
        (home / ".artemis" / "ARTEMIS.md").write_text("x" * 10_000, encoding="utf-8")

        cfg = _cfg(tmp_path, context_layers_max_canon_bytes=100)
        text = cl.load_canon(project, cfg)
        assert "...(truncated)" in text
        assert len(text.encode("utf-8")) < 500

    def test_includes_imported_canon_files(self, tmp_path, home, project):
        external = tmp_path / "external_canon.md"
        external.write_text("external rules", encoding="utf-8")
        cfg = _cfg(tmp_path, context_layers_import_canon=(str(external),))

        assert "external rules" in cl.load_canon(project, cfg)

    def test_missing_imported_path_is_silently_skipped(self, tmp_path, home, project):
        cfg = _cfg(tmp_path, context_layers_import_canon=(str(tmp_path / "nope.md"),))
        assert cl.load_canon(project, cfg) == ""

    def test_includes_memory_session(self, tmp_path, home, project):
        class FakeMemory:
            def read_file(self, name):
                return "remembered fact" if name == "session.md" else ""

        text = cl.load_canon(project, _cfg(tmp_path), memory=FakeMemory())
        assert "remembered fact" in text
        assert "Память предыдущих сессий" in text


class TestSelectSkills:
    def test_matches_by_keyword_overlap(self, tmp_path, home, project):
        _write_skill(
            home / ".artemis" / "skills" / "python-tools" / "SKILL.md",
            description="Short python script for local file analysis",
        )
        skills = cl.select_skills("write a python script to analyze files", project, _cfg(tmp_path))
        assert len(skills) == 1
        assert skills[0].name == "python-tools"

    def test_no_match_returns_empty(self, tmp_path, home, project):
        _write_skill(
            home / ".artemis" / "skills" / "vault-writeback" / "SKILL.md",
            description="Write session notes to Obsidian vault",
        )
        assert cl.select_skills("fix a typo in the readme", project, _cfg(tmp_path)) == []

    def test_respects_max_skills_injected(self, tmp_path, home, project):
        for i in range(5):
            _write_skill(
                home / ".artemis" / "skills" / f"skill-{i}" / "SKILL.md",
                description="python testing tool",
            )
        cfg = _cfg(tmp_path, context_layers_max_skills_injected=2)
        assert len(cl.select_skills("python testing", project, cfg)) == 2

    def test_disabled_returns_empty(self, tmp_path, home, project):
        _write_skill(home / ".artemis" / "skills" / "s" / "SKILL.md", description="python testing")
        cfg = _cfg(tmp_path, context_layers_enabled=False)
        assert cl.select_skills("python testing", project, cfg) == []

    def test_project_skills_dir_is_also_discovered(self, tmp_path, home, project):
        _write_skill(
            project / ".artemis" / "skills" / "local-skill" / "SKILL.md",
            description="project specific testing tool",
        )
        skills = cl.select_skills("testing tool needed", project, _cfg(tmp_path))
        assert any(s.name == "local-skill" for s in skills)

    def test_imported_skills_dir_is_discovered(self, tmp_path, home, project):
        external_dir = tmp_path / "external_skills"
        _write_skill(external_dir / "ext-skill" / "SKILL.md", description="external testing helper")
        cfg = _cfg(tmp_path, context_layers_import_skills=(str(external_dir),))
        skills = cl.select_skills("testing helper", project, cfg)
        assert any(s.name == "ext-skill" for s in skills)


    def test_project_claude_skills_are_not_discovered(self, tmp_path, home, project):
        _write_skill(
            project / ".claude" / "skills" / "cursor-only" / "SKILL.md",
            description="testing helper from claude dir",
        )
        skills = cl.select_skills("testing helper", project, _cfg(tmp_path))
        assert skills == []

    def test_project_ai_skills_are_not_discovered(self, tmp_path, home, project):
        _write_skill(
            project / ".ai" / "skills" / "legacy" / "SKILL.md",
            description="testing helper from ai dir",
        )
        assert cl.select_skills("testing helper", project, _cfg(tmp_path)) == []

    def test_project_skill_name_wins_over_user(self, tmp_path, home, project):
        _write_skill(
            home / ".artemis" / "skills" / "kb-index" / "SKILL.md",
            description="user testing helper",
            body="user-body",
        )
        _write_skill(
            project / ".artemis" / "skills" / "kb-index" / "SKILL.md",
            description="project testing helper",
            body="project-body",
        )
        skills = cl.select_skills("testing helper", project, _cfg(tmp_path))
        assert len(skills) == 1
        assert skills[0].body == "project-body"


class TestSkillsContext:
    def test_truncates_body(self, tmp_path, home, project):
        _write_skill(
            home / ".artemis" / "skills" / "big" / "SKILL.md",
            description="python big", body="y" * 5000,
        )
        cfg = _cfg(tmp_path, context_layers_max_skill_bytes=100)
        skills = cl.select_skills("python big task", project, cfg)
        text = cl.skills_context(skills, cfg)
        assert "...(truncated)" in text

    def test_empty_list_gives_empty_string(self, tmp_path):
        assert cl.skills_context([], _cfg(tmp_path)) == ""


class TestVaultIndex:
    def test_index_injected_and_capped(self, tmp_path, home, project):
        vault = home / ".artemis" / "vault"
        vault.mkdir(parents=True)
        (vault / "INDEX.md").write_text("HEAD-ENTRY\n" + ("x" * 5000), encoding="utf-8")
        cfg = _cfg(tmp_path, context_layers_max_index_bytes=80)
        text = cl.load_vault_index(cfg)
        assert "HEAD-ENTRY" in text
        assert "Индекс базы знаний" in text
        assert "...(truncated)" in text

    def test_missing_index_is_empty(self, tmp_path, home, project):
        assert cl.load_vault_index(_cfg(tmp_path)) == ""

    def test_disabled_skips_index(self, tmp_path, home, project):
        vault = home / ".artemis" / "vault"
        vault.mkdir(parents=True)
        (vault / "INDEX.md").write_text("secret", encoding="utf-8")
        cfg = _cfg(tmp_path, context_layers_enabled=False)
        assert cl.load_vault_index(cfg) == ""


class TestDiscoverSkills:
    def test_flat_md_file(self, tmp_path):
        d = tmp_path / "skills"
        d.mkdir()
        (d / "quick.md").write_text(
            "---\nname: quick-skill\ndescription: quick thing\n---\nBody text", encoding="utf-8"
        )
        skills = cl.discover_skills([d])
        assert len(skills) == 1
        assert skills[0].name == "quick-skill"
        assert skills[0].description == "quick thing"
        assert skills[0].body == "Body text"

    def test_skill_md_name_defaults_to_parent_dir(self, tmp_path):
        d = tmp_path / "skills" / "my-skill"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("No frontmatter here, just body.", encoding="utf-8")

        skills = cl.discover_skills([tmp_path / "skills"])
        assert len(skills) == 1
        assert skills[0].name == "my-skill"
        assert skills[0].description == ""

    def test_missing_dir_is_skipped_not_an_error(self, tmp_path):
        assert cl.discover_skills([tmp_path / "does-not-exist"]) == []


class TestCanonSources:
    def test_lists_contributing_sources(self, tmp_path, home, project):
        (home / ".artemis").mkdir(parents=True)
        (home / ".artemis" / "ARTEMIS.md").write_text("x", encoding="utf-8")
        (project / "AGENTS.md").write_text("y", encoding="utf-8")

        sources = cl.canon_sources(project, _cfg(tmp_path))
        assert "~/.artemis/ARTEMIS.md" in sources
        assert "AGENTS.md" in sources

    def test_disabled_returns_empty(self, tmp_path, home, project):
        (home / ".artemis").mkdir(parents=True)
        (home / ".artemis" / "ARTEMIS.md").write_text("x", encoding="utf-8")
        cfg = _cfg(tmp_path, context_layers_enabled=False)
        assert cl.canon_sources(project, cfg) == []
