from core.context_budget import ContextBudget
from tools.registry import ToolRegistry


def test_read_file_uses_cache_without_touching_disk(tmp_root, sandbox):
    target = tmp_root / "cached.txt"
    # Deliberately not created on disk — proves the cache path never falls
    # through to tools.read_file's actual disk read.
    cache = {str(target.resolve()): "cached content"}
    registry = ToolRegistry(read_cache=cache)

    result = registry.dispatch(
        "read_file", {"path": "cached.txt"}, sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is True
    assert "cached content" in result.content


def test_read_file_falls_back_to_disk_when_not_cached(tmp_root, sandbox):
    target = tmp_root / "real.txt"
    target.write_text("from disk", encoding="utf-8")
    registry = ToolRegistry(read_cache={})

    result = registry.dispatch(
        "read_file", {"path": "real.txt"}, sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is True
    assert "from disk" in result.content


def test_read_file_cache_miss_for_uncached_path_still_reads_disk(tmp_root, sandbox):
    other = tmp_root / "other.txt"
    other.write_text("other content", encoding="utf-8")
    target = tmp_root / "target.txt"
    target.write_text("target content", encoding="utf-8")
    # cache only knows about "other.txt" — "target.txt" must be read fresh
    cache = {str(other.resolve()): "stale cached value"}
    registry = ToolRegistry(read_cache=cache)

    result = registry.dispatch(
        "read_file", {"path": "target.txt"}, sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert "target content" in result.content
    assert "stale cached value" not in result.content


def test_read_file_cache_hit_still_respects_context_budget(tmp_root, sandbox):
    target = tmp_root / "big.txt"
    cache = {str(target.resolve()): "x" * 500}
    registry = ToolRegistry(read_cache=cache)
    budget = ContextBudget(100)

    result = registry.dispatch(
        "read_file", {"path": "big.txt"}, sandbox, "EXECUTION", budget,
    )

    assert result.was_truncated is True
    assert len(result.content.encode("utf-8")) <= 130


def test_no_read_cache_behaves_like_before(tmp_root, sandbox):
    target = tmp_root / "plain.txt"
    target.write_text("plain content", encoding="utf-8")
    registry = ToolRegistry()  # read_cache defaults to {}

    result = registry.dispatch(
        "read_file", {"path": "plain.txt"}, sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert "plain content" in result.content
