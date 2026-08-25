from datetime import date

from agent.vault_writeback import (
    append_index_line,
    build_note_body,
    ensure_vault_writeback,
    plan_wrote_vault,
    slugify,
    wants_writeback,
)
from config.manager import ConfigManager
from core.path_sandbox import PathSandbox


def test_wants_writeback_on_skill_or_keywords():
    assert wants_writeback("hello", ["kb-writeback"]) is True
    assert wants_writeback("пополни базу знаний", []) is True
    assert wants_writeback("fix typo in readme", []) is False


def test_plan_wrote_vault():
    assert plan_wrote_vault(["vault/INDEX.md"]) is True
    assert plan_wrote_vault(["notes.txt"]) is False


def test_append_index_line_newest_first():
    old = "# Artemis knowledge index\n\nNewest first.\n\n- (empty — first session)\n"
    new = append_index_line(old, "- [2026-08-25] Hello — vault/sessions/2026-08-25-hello.md")
    assert "- [2026-08-25] Hello" in new
    assert "(empty" not in new
    # newest near the top
    assert new.index("- [2026-08-25]") < len(new) // 2


def test_ensure_writeback_writes_session_and_index(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "vault"
    (vault / "sessions").mkdir(parents=True)
    (vault / "INDEX.md").write_text(
        "# Artemis knowledge index\n\nNewest first.\n\n- (empty — first session has not written a note yet)\n",
        encoding="utf-8",
    )
    sandbox = PathSandbox(root, vault_root=vault)
    cfg = ConfigManager(path=tmp_path / "c.json").load_snapshot()

    wrote = ensure_vault_writeback(
        task="пополни базу знаний: vault alias works",
        summary="Fixed path confusion between stub and live vault.",
        written=[],
        skills_selected=["kb-writeback"],
        sandbox=sandbox,
        cfg=cfg,
    )

    assert "vault/INDEX.md" in wrote
    assert any(p.startswith("vault/sessions/") for p in wrote)
    index = (vault / "INDEX.md").read_text(encoding="utf-8")
    assert "vault alias works" in index or "пополни" in index
    assert "(empty" not in index
    session_files = list((vault / "sessions").glob("*.md"))
    assert len(session_files) == 1
    assert "Fixed path confusion" in session_files[0].read_text(encoding="utf-8")


def test_ensure_writeback_skips_if_plan_already_wrote(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "INDEX.md").write_text("# idx\n", encoding="utf-8")
    sandbox = PathSandbox(root, vault_root=vault)
    cfg = ConfigManager(path=tmp_path / "c.json").load_snapshot()

    wrote = ensure_vault_writeback(
        task="пополни базу",
        summary="x",
        written=["vault/sessions/2026-08-25-x.md"],
        skills_selected=["kb-writeback"],
        sandbox=sandbox,
        cfg=cfg,
    )
    assert wrote == []


def test_slugify_and_note_body():
    assert "hello" in slugify("Hello, World!")
    body = build_note_body("task A", "summary B")
    assert date.today().isoformat() in body
    assert "task A" in body
    assert "summary B" in body
