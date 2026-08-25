from pathlib import Path

import pytest
from fastapi import HTTPException

import api.server as server
from api.browse import BrowseUnavailable
from config.manager import ConfigManager
from sessions.manager import SessionStore


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_config_mgr", ConfigManager(path=tmp_path / "config.json"))
    monkeypatch.setattr(server, "_session_store", SessionStore(db_path=tmp_path / "test.sqlite3"))
    yield


async def test_browse_dir_returns_native_path(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "pick_directory", lambda initial=None: str(tmp_path))
    result = await server.browse_dir({})
    assert result == {"path": str(tmp_path), "cancelled": False}


async def test_browse_dir_cancelled(monkeypatch):
    monkeypatch.setattr(server, "pick_directory", lambda initial=None: None)
    result = await server.browse_dir({"initial": "C:/x"})
    assert result == {"path": None, "cancelled": True}


async def test_browse_dir_oserror_returns_501(monkeypatch):
    def boom(initial=None):
        raise OSError(-2147467262, "Interface not supported")
    monkeypatch.setattr(server, "pick_directory", boom)
    with pytest.raises(HTTPException) as exc:
        await server.browse_dir({})
    assert exc.value.status_code == 501


def test_pick_directory_uses_pyside(monkeypatch, tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.setattr("api.browse._pick_pyside", lambda initial: str(folder))
    monkeypatch.setattr(
        "api.browse._pick_tkinter",
        lambda initial: (_ for _ in ()).throw(AssertionError("tkinter should not run")),
    )
    from api.browse import pick_directory
    assert Path(pick_directory("/tmp")).resolve() == folder.resolve()


def test_pick_directory_pyside_cancel(monkeypatch):
    monkeypatch.setattr("api.browse._pick_pyside", lambda initial: None)
    from api.browse import pick_directory
    assert pick_directory() is None


def test_pick_directory_pyside_error_falls_back_to_tkinter(monkeypatch):
    monkeypatch.setattr(
        "api.browse._pick_pyside",
        lambda initial: (_ for _ in ()).throw(BrowseUnavailable("no qt")),
    )
    monkeypatch.setattr("api.browse._pick_tkinter", lambda initial: "/home/n/proj")
    from api.browse import pick_directory
    assert pick_directory() == "/home/n/proj"


async def test_browse_dir_unavailable(monkeypatch):
    def boom(initial=None):
        raise BrowseUnavailable("no gui")
    monkeypatch.setattr(server, "pick_directory", boom)
    with pytest.raises(HTTPException) as exc:
        await server.browse_dir({})
    assert exc.value.status_code == 501


async def test_resolve_dir_maps_bare_name_to_known_project(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_HERE", tmp_path / "artemis" / "api")
    target = tmp_path / "dsinvent"
    target.mkdir()
    server._session_store.create_session(project_root=str(target), task="t")
    result = await server.resolve_dir({"hint": "dsinvent"})
    assert result["resolved"] is True
    assert Path(result["path"]).resolve() == target.resolve()


async def test_resolve_dir_unknown_name_returns_unresolved(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_HERE", tmp_path / "artemis" / "api")
    result = await server.resolve_dir({"hint": "no-such-artemis-repo-xyz"})
    assert result["resolved"] is False
    assert result["path"] is None


async def test_resolve_dir_requires_hint():
    with pytest.raises(HTTPException) as exc:
        await server.resolve_dir({})
    assert exc.value.status_code == 400
