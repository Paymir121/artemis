import dataclasses
import json

import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import SESSION_END


def test_empty_file_request_does_not_fail_the_run(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    for i in range(5):
        (root / f"f{i}.py").write_text("x = 1\n", encoding="utf-8")

    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)
    snap = ConfigManager(path=tmp_path / "cfg.json").load_snapshot()
    cfg = dataclasses.replace(
        snap,
        large_project_threshold=3,
        mega_project_threshold=10_000,
        context_layers_enabled=False,
        mcp_servers=(),
    )

    def chat(messages, **_kw):
        user = messages[-1]["content"]
        if "JSON file request" in user:
            return json.dumps({
                "type": "file_request",
                "data": {"files": [], "reason": "shopping, not this repo"},
            })
        if "JSON plan" in user:
            return json.dumps({
                "type": "plan",
                "data": {"steps": [], "memory_update_needed": False},
            })
        return json.dumps({
            "type": "final",
            "data": {
                "summary": "В этом репозитории нет каталога Ozon.",
                "files_written": [],
                "memory_updates": {},
            },
        })

    monkeypatch.setattr(runner, "chat", chat)
    events = []
    assert runner.run_agent("найди кресло на озон", root, cfg, EventBus(on_post=events.append)) is True
    assert any(e.kind == SESSION_END for e in events)
