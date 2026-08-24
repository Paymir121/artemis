from pathlib import Path

from core.path_sandbox import PathSandbox
from tools.delete_file import delete_file


def test_delete_file_removes_existing(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    target = root / "notes.txt"
    target.write_text("bye", encoding="utf-8")
    result = delete_file("notes.txt", PathSandbox(root))
    assert result.ok is True
    assert not target.exists()


def test_delete_file_missing_fails(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    result = delete_file("notes.txt", PathSandbox(root))
    assert result.ok is False
    assert "not found" in result.content


def test_delete_file_refuses_directory(tmp_path):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    result = delete_file("sub", PathSandbox(root))
    assert result.ok is False
    assert "directory" in result.content


def test_delete_file_refuses_escape(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    result = delete_file("../secret.txt", PathSandbox(root))
    assert result.ok is False
