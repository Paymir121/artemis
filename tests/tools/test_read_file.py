from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from tools.read_file import is_absent_read, read_file


def test_read_file_missing_is_not_ok(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    result = read_file("config/config.json", PathSandbox(root), ContextBudget(4096))
    assert result.ok is False
    assert result.content == "file not found: config/config.json"


def test_read_file_directory_is_not_ok(tmp_path):
    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    result = read_file("config", PathSandbox(root), ContextBudget(4096))
    assert result.ok is False
    assert result.content == "not a file: config"


def test_is_absent_read_detects_missing_and_not_file():
    assert is_absent_read("file not found: logger/py_logger.py") is True
    assert is_absent_read("not a file: config") is True
    assert is_absent_read("[Errno 2] No such file or directory: 'x'") is True
    assert is_absent_read("Path '../secret' escapes project root") is False


def test_read_file_success(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
    result = read_file("a.py", PathSandbox(root), ContextBudget(4096))
    assert result.ok is True
    assert "print(1)" in result.content
