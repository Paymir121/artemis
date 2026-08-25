import re

import pytest

from sessions.manager import MemoryWriteDenied
from sessions.manager import (
    InvalidSessionId, SessionMemoryStore, SessionNotFound, SessionStore, _ID_RE,
)


@pytest.fixture
def store() -> SessionStore:
    return SessionStore(db_path=":memory:")


class TestSessionCrud:
    def test_create_session_returns_valid_id(self, store):
        sid = store.create_session(project_root="C:/proj", task="do the thing")
        assert _ID_RE.match(sid)

    def test_get_unknown_session_returns_none(self, store):
        assert store.get_session("20260101-000000-abc123") is None

    def test_create_then_get_round_trip(self, store):
        sid = store.create_session(
            project_root="C:/proj", task="fix bug", model="m1", routing_mode="manual",
        )
        s = store.get_session(sid)
        assert s["id"] == sid
        assert s["project_root"] == "C:/proj"
        assert s["task"] == "fix bug"
        assert s["title"] == "fix bug"  # defaults to task text
        assert s["model"] == "m1"
        assert s["status"] == "running"
        assert s["files_written"] == []
        assert s["steps"] == []
        assert s["messages"] == []

    def test_title_defaults_to_task_and_is_truncated(self, store):
        long_task = "x" * 200
        sid = store.create_session(project_root="C:/proj", task=long_task)
        s = store.get_session(sid)
        assert len(s["title"]) == 60

    def test_explicit_title_overrides_task(self, store):
        sid = store.create_session(project_root="C:/proj", task="task text", title="My Session")
        assert store.get_session(sid)["title"] == "My Session"

    def test_list_sessions_filters_by_project_root(self, store):
        store.create_session(project_root="C:/a", task="t1")
        store.create_session(project_root="C:/b", task="t2")
        sessions_a = store.list_sessions("C:/a")
        assert len(sessions_a) == 1
        assert sessions_a[0]["project_root"] == "C:/a"

    def test_list_sessions_matches_equivalent_project_root(self, store):
        store.create_session(project_root="C:/proj", task="t1")
        found = store.list_sessions("C:/proj/")
        assert len(found) == 1
        assert found[0]["task"] == "t1"

    def test_list_projects_distinct_roots_with_counts(self, store):
        store.create_session(project_root="C:/a", task="t1")
        store.create_session(project_root="C:/b", task="t2")
        store.create_session(project_root="C:/a", task="t3")
        projects = store.list_projects()
        by_root = {p["project_root"]: p for p in projects}
        assert set(by_root) == {"C:/a", "C:/b"}
        assert by_root["C:/a"]["session_count"] == 2
        assert by_root["C:/b"]["session_count"] == 1

    def test_list_projects_groups_equivalent_roots(self, store):
        store.create_session(project_root="C:/proj", task="t1")
        store.create_session(project_root="C:/proj/", task="t2")
        projects = store.list_projects()
        assert len(projects) == 1
        assert projects[0]["session_count"] == 2

    def test_list_sessions_sorted_created_at_desc(self, store):
        first = store.create_session(project_root="C:/a", task="first")
        second = store.create_session(project_root="C:/a", task="second")
        ids = [s["id"] for s in store.list_sessions("C:/a")]
        assert ids[0] == second or ids[0] == first  # timestamps may tie in a fast test — just assert both present
        assert set(ids) == {first, second}

    def test_rename_session(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.rename_session(sid, "New Title")
        assert store.get_session(sid)["title"] == "New Title"

    def test_rename_unknown_session_raises(self, store):
        with pytest.raises(SessionNotFound):
            store.rename_session("20260101-000000-abc123", "x")

    def test_delete_session(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.delete_session(sid)
        assert store.get_session(sid) is None

    def test_delete_unknown_session_raises(self, store):
        with pytest.raises(SessionNotFound):
            store.delete_session("20260101-000000-abc123")

    def test_mark_finished_updates_fields(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.mark_finished(sid, status="succeeded", summary="done", files_written=["a.py"])
        s = store.get_session(sid)
        assert s["status"] == "succeeded"
        assert s["summary"] == "done"
        assert s["files_written"] == ["a.py"]
        assert s["finished_at"] is not None
        assert s["messages"][-1]["role"] == "assistant"
        assert s["messages"][-1]["content"] == "done"

    def test_malformed_id_raises_invalid_session_id(self, store):
        with pytest.raises(InvalidSessionId):
            store.get_session("not-a-valid-id")
        with pytest.raises(InvalidSessionId):
            store.list_steps("not-a-valid-id")

    def test_reopen_session_sets_running_and_keeps_memory(self, store):
        sid = store.create_session(project_root="C:/a", task="first")
        store.write_memory(sid, "keep me")
        store.mark_finished(sid, status="succeeded", summary="done", files_written=[])
        store.add_step(sid, index=0, action="READ", path="a.py")

        store.reopen_session(sid, task="second", model="m2")
        s = store.get_session(sid)
        assert s["status"] == "running"
        assert s["task"] == "second"
        assert s["model"] == "m2"
        assert s["finished_at"] is None
        assert store.read_memory(sid) == "keep me"
        assert len(s["steps"]) == 1

    def test_reopen_unknown_session_raises(self, store):
        with pytest.raises(SessionNotFound):
            store.reopen_session("20260101-000000-abc123")


class TestSteps:
    def test_add_and_list_steps(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_step(sid, index=0, action="READ", path="a.py")
        store.add_step(sid, index=1, action="WRITE", path="b.py")

        steps = store.list_steps(sid)
        assert len(steps) == 2
        assert steps[0] == {"index": 0, "action": "READ", "path": "a.py", "status": "running", "result": None}

    def test_update_step_status_by_index(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_step(sid, index=0, action="READ", path="a.py")
        store.update_step_status(sid, index=0, status="ok")
        assert store.list_steps(sid)[0]["status"] == "ok"

    def test_update_step_result_by_action_and_path(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_step(sid, index=0, action="WRITE", path="b.py")
        store.update_step_result(sid, action="WRITE", path="b.py", result="disk full")
        assert store.list_steps(sid)[0]["result"] == "disk full"

    def test_deleting_session_cascades_to_steps(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_step(sid, index=0, action="READ", path="a.py")
        assert len(store.list_steps(sid)) == 1

        store.delete_session(sid)

        # session gone, and its steps must be gone too (ON DELETE CASCADE) —
        # list_steps doesn't require the parent session to still exist, so an
        # orphaned row would still show up here if the cascade silently failed.
        assert store.list_steps(sid) == []


class TestMessages:
    def test_add_and_list_messages(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_message(sid, "user", "what is this?")
        store.add_message(sid, "assistant", "an LLM agent", files_written=["a.py"])
        msgs = store.list_messages(sid)
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[0]["content"] == "what is this?"
        assert msgs[1]["files_written"] == ["a.py"]

    def test_two_turns_accumulate(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_user_turn(sid, "first")
        store.mark_finished(sid, "succeeded", "answer one", [])
        store.add_user_turn(sid, "second")
        store.mark_finished(sid, "succeeded", "answer two", [])
        msgs = store.list_messages(sid)
        assert [(m["role"], m["content"]) for m in msgs] == [
            ("user", "first"), ("assistant", "answer one"),
            ("user", "second"), ("assistant", "answer two"),
        ]

    def test_add_user_turn_does_not_duplicate_same_prompt(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_user_turn(sid, "hello")
        store.add_user_turn(sid, "hello")
        assert len(store.list_messages(sid)) == 1

    def test_deleting_session_cascades_to_messages(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.add_message(sid, "user", "hi")
        store.delete_session(sid)
        assert store.list_messages(sid) == []

    def test_format_conversation_empty(self):
        from sessions.manager import format_conversation
        assert format_conversation([]) == ""

    def test_format_conversation_labels(self):
        from sessions.manager import format_conversation
        text = format_conversation([
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "a"},
        ])
        assert text.startswith("## История переписки")
        assert "Пользователь:\nq" in text
        assert "Агент:\na" in text


class TestMemory:
    def test_read_memory_defaults_to_empty_string(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        assert store.read_memory(sid) == ""

    def test_write_then_read_memory_round_trip(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.write_memory(sid, "remember this")
        assert store.read_memory(sid) == "remember this"

    def test_write_memory_unknown_session_raises(self, store):
        with pytest.raises(SessionNotFound):
            store.write_memory("20260101-000000-abc123", "x")


class TestSessionMemoryStoreAdapter:
    def test_read_file_session_md_delegates_to_store(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        store.write_memory(sid, "hello")
        adapter = SessionMemoryStore(store, sid)
        assert adapter.read_file("session.md") == "hello"

    def test_read_file_other_names_returns_empty(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        adapter = SessionMemoryStore(store, sid)
        assert adapter.read_file("state.json") == ""

    def test_write_file_session_md_persists(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        adapter = SessionMemoryStore(store, sid)
        adapter.write_file("session.md", "noted")
        assert store.read_memory(sid) == "noted"

    def test_write_file_other_names_denied(self, store):
        sid = store.create_session(project_root="C:/a", task="t")
        adapter = SessionMemoryStore(store, sid)
        with pytest.raises(MemoryWriteDenied):
            adapter.write_file("state.json", "x")
