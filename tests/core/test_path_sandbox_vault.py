import pytest

from core.path_sandbox import PathSandbox, PathSandboxError
from core.context_budget import ContextBudget
from tools.read_file import read_file
from tools.write_file import write_file


def test_vault_alias_read_and_write(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "INDEX.md").write_text("# hi\n", encoding="utf-8")
    sandbox = PathSandbox(root, vault_root=vault)

    read = read_file("vault/INDEX.md", sandbox, ContextBudget(4096))
    assert read.ok is True
    assert "# hi" in read.content

    written = write_file("vault/sessions/note.md", "fact", sandbox)
    assert written.ok is True
    assert (vault / "sessions" / "note.md").read_text(encoding="utf-8") == "fact"


def test_vault_alias_blocks_parent_escape(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "inner" / "vault"
    vault.mkdir(parents=True)
    sandbox = PathSandbox(root, vault_root=vault)
    with pytest.raises(PathSandboxError, match="escapes knowledge vault"):
        sandbox.validate("vault/../../outside.txt", write=True)


def test_write_outside_project_and_vault_fails(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "other" / "x.txt"
    sandbox = PathSandbox(root, extra_write_roots=[vault], vault_root=vault)
    result = write_file(str(outside), "nope", sandbox)
    assert result.ok is False


def test_extra_write_root_allows_direct_path(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    sandbox = PathSandbox(root, extra_write_roots=[vault], vault_root=vault)
    target = vault / "INDEX.md"
    result = write_file(str(target), "idx", sandbox)
    assert result.ok is True
    assert target.read_text(encoding="utf-8") == "idx"
