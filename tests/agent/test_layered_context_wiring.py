import dataclasses
import json

import agent.context_layers as cl
import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import CONTEXT_LAYERS_LOADED


def _cfg(tmp_path, **overrides):
    snap = ConfigManager(path=tmp_path / "artemis_config.json").load_snapshot()
    return dataclasses.replace(snap, **overrides) if overrides else snap


def _project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
    return root


def _final_raw():
    return json.dumps({
        "type": "final",
        "data": {
            "summary": "done", "tests_ran": False, "tests_passed": None,
            "files_written": [], "memory_updates": {},
        },
    })


def _plan_raw():
    return json.dumps({"type": "plan", "data": {"steps": [], "memory_update_needed": False}})


def test_canon_text_is_folded_into_plan_system_prompt(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")
    (home / ".artemis").mkdir(parents=True)
    (home / ".artemis" / "ARTEMIS.md").write_text("NEVER use bare except.", encoding="utf-8")

    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = {"n": 0, "saw_canon_in_plan_call": False}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        system = messages[0]["content"]
        if calls["n"] == 1:
            calls["saw_canon_in_plan_call"] = "NEVER use bare except." in system
            return _plan_raw()
        return _final_raw()

    monkeypatch.setattr(runner, "chat", fake_chat)

    events = []
    bus = EventBus(on_post=events.append)

    result = runner.run_agent("do something", root, _cfg(tmp_path), bus)

    assert result is True
    assert calls["saw_canon_in_plan_call"] is True
    layered_events = [e for e in events if e.kind == CONTEXT_LAYERS_LOADED]
    assert len(layered_events) == 1
    assert "~/.artemis/ARTEMIS.md" in layered_events[0].data["canon_sources"]


def test_no_canon_present_means_no_event_and_no_extra_prompt_text(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")  # nothing created here

    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = {"n": 0}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        return _plan_raw() if calls["n"] == 1 else _final_raw()

    monkeypatch.setattr(runner, "chat", fake_chat)

    events = []
    bus = EventBus(on_post=events.append)

    assert runner.run_agent("do something", root, _cfg(tmp_path), bus) is True
    assert not any(e.kind == CONTEXT_LAYERS_LOADED for e in events)


def test_context_layers_disabled_skips_everything(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")
    (home / ".artemis").mkdir(parents=True)
    (home / ".artemis" / "ARTEMIS.md").write_text("should not appear", encoding="utf-8")

    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = {"n": 0, "saw_canon": False}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        if calls["n"] == 1 and "should not appear" in messages[0]["content"]:
            calls["saw_canon"] = True
        return _plan_raw() if calls["n"] == 1 else _final_raw()

    monkeypatch.setattr(runner, "chat", fake_chat)

    events = []
    bus = EventBus(on_post=events.append)
    cfg = _cfg(tmp_path, context_layers_enabled=False)

    assert runner.run_agent("do something", root, cfg, bus) is True
    assert calls["saw_canon"] is False
    assert not any(e.kind == CONTEXT_LAYERS_LOADED for e in events)


def test_second_run_in_same_session_sees_written_memory(tmp_path, monkeypatch):
    """Two runs sharing a session_id: the final of the first writes session.md,
    the plan prompt of the second includes '## Память предыдущих сессий'."""
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")

    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    from sessions.manager import SessionStore
    store = SessionStore(db_path=tmp_path / "s.sqlite3")
    sid = store.create_session(project_root=str(root), task="first")

    plan_systems: list[str] = []
    n = {"calls": 0}

    def fake_chat(messages, **kw):
        n["calls"] += 1
        if n["calls"] % 2 == 1:
            plan_systems.append(messages[0]["content"])
            return json.dumps({
                "type": "plan",
                "data": {"steps": [], "memory_update_needed": True},
            })
        return json.dumps({
            "type": "final",
            "data": {
                "summary": "done", "tests_ran": False, "tests_passed": None,
                "files_written": [],
                "memory_updates": {"session.md": "user prefers pytest"},
            },
        })

    monkeypatch.setattr(runner, "chat", fake_chat)
    cfg = _cfg(tmp_path)

    assert runner.run_agent("first", root, cfg, EventBus(), session_id=sid, session_store=store) is True
    assert runner.run_agent("second", root, cfg, EventBus(), session_id=sid, session_store=store) is True

    assert "Память предыдущих сессий" not in plan_systems[0]
    assert "Память предыдущих сессий" in plan_systems[1]
    assert "user prefers pytest" in plan_systems[1]


def test_second_run_sees_prior_conversation_in_plan(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(cl, "global_profile_dir", lambda: home / ".artemis")
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    from sessions.manager import SessionStore
    store = SessionStore(db_path=tmp_path / "s.sqlite3")
    sid = store.create_session(project_root=str(root), task="first")

    plan_systems: list[str] = []
    n = {"calls": 0}

    def fake_chat(messages, **kw):
        n["calls"] += 1
        if n["calls"] % 2 == 1:
            plan_systems.append(messages[0]["content"])
            return _plan_raw()
        return _final_raw()

    monkeypatch.setattr(runner, "chat", fake_chat)
    cfg = _cfg(tmp_path)

    assert runner.run_agent("what is this?", root, cfg, EventBus(), session_id=sid, session_store=store) is True
    store.add_message(sid, "assistant", "Artemis is an LLM coding agent.")
    assert runner.run_agent("and who wrote it?", root, cfg, EventBus(), session_id=sid, session_store=store) is True

    assert "История переписки" not in plan_systems[0]
    assert "История переписки" in plan_systems[1]
    assert "Artemis is an LLM coding agent." in plan_systems[1]
    assert "and who wrote it?" not in plan_systems[1]
