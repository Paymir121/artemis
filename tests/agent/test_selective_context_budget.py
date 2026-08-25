import dataclasses

import agent.runner as runner
from config.manager import ConfigManager


def test_build_selective_context_respects_max_context_bytes(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    files = []
    for i in range(10):
        path = root / f"f{i}.txt"
        path.write_text("x" * 400, encoding="utf-8")
        files.append(path)

    snap = ConfigManager(path=tmp_path / "cfg.json").load_snapshot()
    cfg = dataclasses.replace(snap, max_context_bytes=900, max_file_bytes=5000)

    text = runner._build_selective_context(root, files, cfg)

    assert "f0.txt" in text
    assert text.count("###") < 10
    assert len(text) <= cfg.max_context_bytes + 20
