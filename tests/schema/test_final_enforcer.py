import pytest

from schema.final_enforcer import enforce_final
from schema.validator import ValidationError


def _final(files_written):
    return {"type": "final", "data": {"files_written": files_written}}


def test_matching_files_ok():
    enforce_final(_final(["a.py", "b.py"]), actual_written=["a.py", "b.py"])


def test_matching_ignores_order():
    enforce_final(_final(["b.py", "a.py"]), actual_written=["a.py", "b.py"])


def test_missing_declared_file_rejected():
    with pytest.raises(ValidationError, match="written but not declared"):
        enforce_final(_final([]), actual_written=["a.py"])


def test_phantom_declared_file_rejected():
    with pytest.raises(ValidationError, match="declared but not written"):
        enforce_final(_final(["a.py", "b.py"]), actual_written=["a.py"])


def test_both_missing_and_phantom_reported():
    with pytest.raises(ValidationError) as exc:
        enforce_final(_final(["b.py"]), actual_written=["a.py"])
    msg = str(exc.value)
    assert "written but not declared" in msg
    assert "declared but not written" in msg
