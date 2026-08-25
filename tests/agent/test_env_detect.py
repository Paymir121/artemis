from pathlib import Path

from agent.env_detect import seed_user_profile


def _template(src: Path) -> None:
    (src / "ARTEMIS.md").parent.mkdir(parents=True, exist_ok=True)
    (src / "ARTEMIS.md").write_text("canon-template", encoding="utf-8")
    skill = src / "skills" / "kb-index" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text("---\ndescription: index\n---\nbody", encoding="utf-8")
    (src / "vault").mkdir(parents=True, exist_ok=True)
    (src / "vault" / "INDEX.md").write_text("# index\n", encoding="utf-8")


def test_seed_copies_missing_files(tmp_path):
    src = tmp_path / "install"
    dest = tmp_path / "user" / ".artemis"
    _template(src)

    copied = seed_user_profile(install_dir=src, dest_dir=dest)

    assert "ARTEMIS.md" in copied
    assert (dest / "ARTEMIS.md").read_text(encoding="utf-8") == "canon-template"
    assert (dest / "vault" / "INDEX.md").is_file()
    assert any(p.endswith("SKILL.md") for p in copied)


def test_seed_does_not_overwrite_existing(tmp_path):
    src = tmp_path / "install"
    dest = tmp_path / "user" / ".artemis"
    _template(src)
    dest.mkdir(parents=True)
    (dest / "ARTEMIS.md").write_text("user-edited", encoding="utf-8")

    copied = seed_user_profile(install_dir=src, dest_dir=dest)

    assert "ARTEMIS.md" not in copied
    assert (dest / "ARTEMIS.md").read_text(encoding="utf-8") == "user-edited"
    assert (dest / "vault" / "INDEX.md").is_file()


def test_seed_missing_install_dir_returns_empty(tmp_path):
    assert seed_user_profile(install_dir=tmp_path / "nope", dest_dir=tmp_path / "dest") == []
