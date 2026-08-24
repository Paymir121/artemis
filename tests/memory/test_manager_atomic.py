import os
from pathlib import Path

import pytest

from memory.manager import MemoryManager, MemoryWriteDenied


@pytest.fixture
def memory(tmp_path: Path) -> MemoryManager:
    return MemoryManager(memory_dir=tmp_path / ".artemis_memory", writable_files=["session.md"])


def test_write_file_round_trips(memory: MemoryManager):
    memory.write_file("session.md", "hello")
    assert memory.read_file("session.md") == "hello"


def test_write_file_denies_non_writable_filename(memory: MemoryManager):
    with pytest.raises(MemoryWriteDenied):
        memory.write_file("forbidden.txt", "x")


def test_write_file_denies_path_escaping_memory_dir(memory: MemoryManager):
    with pytest.raises(MemoryWriteDenied):
        memory.write_file("../../escape.md", "x")


def test_write_file_leaves_no_tmp_file_behind(memory: MemoryManager, tmp_path: Path):
    memory.write_file("session.md", "content")
    target = tmp_path / ".artemis_memory" / "session.md"
    assert target.exists()
    assert not target.with_suffix(target.suffix + ".tmp").exists()


def test_write_file_is_atomic_original_survives_a_failed_replace(memory: MemoryManager, tmp_path: Path, monkeypatch):
    memory.write_file("session.md", "original")

    def _boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(OSError):
        memory.write_file("session.md", "corrupted")

    # os.replace failed *after* the new content was staged in the .tmp file —
    # the real target must still hold the last successfully committed content.
    assert memory.read_file("session.md") == "original"
