import pytest
from fastapi import HTTPException

import api.server as server
from config.manager import ConfigManager
from sessions.manager import SessionStore


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_config_mgr", ConfigManager(path=tmp_path / "config.json"))
    monkeypatch.setattr(server, "_session_store", SessionStore(db_path=tmp_path / "test.sqlite3"))
    server._current_run.reset()
    yield
    server._current_run.reset()


async def test_list_projects_returns_distinct_roots():
    server._session_store.create_session(project_root="C:/a", task="t1")
    server._session_store.create_session(project_root="C:/b", task="t2")
    server._session_store.create_session(project_root="C:/a", task="t3")

    result = await server.list_projects()

    by_root = {p["project_root"]: p for p in result["projects"]}
    assert set(by_root) == {"C:/a", "C:/b"}
    assert by_root["C:/a"]["session_count"] == 2
    assert by_root["C:/b"]["session_count"] == 1


async def test_list_projects_includes_work_dir_without_sessions():
    server._config_mgr.write_raw({"work_dir": "C:/orphan"})

    result = await server.list_projects()

    assert result["projects"][0]["project_root"] == "C:/orphan"
    assert result["projects"][0]["session_count"] == 0


async def test_list_projects_does_not_duplicate_work_dir_already_in_sessions():
    server._config_mgr.write_raw({"work_dir": "C:/a"})
    server._session_store.create_session(project_root="C:/a", task="t1")

    result = await server.list_projects()

    assert [p["project_root"] for p in result["projects"]] == ["C:/a"]
    assert result["projects"][0]["session_count"] == 1


async def test_list_sessions_filters_by_project_root():
    server._session_store.create_session(project_root="C:/a", task="t1")
    server._session_store.create_session(project_root="C:/b", task="t2")

    result = await server.list_sessions(project_root="C:/a")

    assert len(result["sessions"]) == 1
    assert result["sessions"][0]["project_root"] == "C:/a"
    assert result["sessions"][0]["task"] == "t1"


async def test_get_session_includes_steps():
    sid = server._session_store.create_session(project_root="C:/a", task="t")
    server._session_store.add_step(sid, index=0, action="READ", path="a.py")

    result = await server.get_session(sid)

    assert result["session"]["id"] == sid
    assert result["session"]["steps"][0]["path"] == "a.py"
    assert result["session"]["messages"] == []


async def test_get_session_includes_messages():
    sid = server._session_store.create_session(project_root="C:/a", task="t")
    server._session_store.add_message(sid, "user", "hello")
    server._session_store.add_message(sid, "assistant", "hi there")

    result = await server.get_session(sid)

    assert [m["role"] for m in result["session"]["messages"]] == ["user", "assistant"]
    assert result["session"]["messages"][1]["content"] == "hi there"


async def test_get_unknown_session_returns_404():
    with pytest.raises(HTTPException) as exc:
        await server.get_session("20260101-000000-abc123")
    assert exc.value.status_code == 404


async def test_get_malformed_session_id_returns_400():
    with pytest.raises(HTTPException) as exc:
        await server.get_session("not-a-valid-id")
    assert exc.value.status_code == 400


async def test_patch_renames_session():
    sid = server._session_store.create_session(project_root="C:/a", task="t")
    result = await server.rename_session(sid, {"title": "New Title"})
    assert result == {"ok": True}
    assert server._session_store.get_session(sid)["title"] == "New Title"


async def test_delete_unknown_session_returns_404():
    with pytest.raises(HTTPException) as exc:
        await server.delete_session("20260101-000000-abc123")
    assert exc.value.status_code == 404


async def test_delete_running_session_returns_409():
    sid = server._session_store.create_session(project_root="C:/a", task="t")
    server._current_run.status = "running"
    server._current_run.session_id = sid

    with pytest.raises(HTTPException) as exc:
        await server.delete_session(sid)
    assert exc.value.status_code == 409
    assert server._session_store.get_session(sid) is not None


async def test_delete_idle_session_succeeds():
    sid = server._session_store.create_session(project_root="C:/a", task="t")
    result = await server.delete_session(sid)
    assert result == {"ok": True}
    assert server._session_store.get_session(sid) is None


async def test_status_without_session_id_is_idle_when_none_current():
    result = await server.get_status()
    assert result["status"] == "idle"
    assert result["session_id"] is None


async def test_status_with_session_id_reads_from_store():
    sid = server._session_store.create_session(project_root="C:/a", task="hello")
    server._session_store.mark_finished(sid, status="succeeded", summary="ok", files_written=["a.py"])

    result = await server.get_status(session_id=sid)

    assert result["session_id"] == sid
    assert result["status"] == "succeeded"
    assert result["summary"] == "ok"
    assert result["files_written"] == ["a.py"]
