"""
SessionStore — all session/step bookkeeping (SQLite via SQLAlchemy), plus
SessionMemoryStore, the persistence adapter Orchestrator and context_layers
use via the MemoryStore protocol (read_file/write_file) backed by a
session's memory_md column.
"""

import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from sqlalchemy import func, select

from sessions.db import make_engine, make_session_factory
from sessions.exceptions import MemoryWriteDenied
from sessions.models import AgentSession, SessionMessage, Step

_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


def normalize_project_root(path: str) -> str:
    """Slash/case-insensitive key so C:/proj and C:\\proj are the same project."""
    return os.path.normcase(os.path.normpath((path or "").strip()))

__all__ = [
    "SessionStore", "SessionMemoryStore", "MemoryStore", "MemoryWriteDenied",
    "SessionNotFound", "InvalidSessionId", "format_conversation",
    "normalize_project_root",
]


class SessionNotFound(Exception):
    pass


class InvalidSessionId(Exception):
    pass


def _new_id() -> str:
    return f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_id(session_id: str) -> None:
    if not _ID_RE.match(session_id):
        raise InvalidSessionId(f"malformed session id: {session_id!r}")


def _session_to_dict(row: AgentSession, include_steps: bool = False, include_messages: bool = False) -> dict:
    data = {
        "id":            row.id,
        "project_root":  row.project_root,
        "title":         row.title,
        "task":          row.task,
        "model":         row.model,
        "routing_mode":  row.routing_mode,
        "status":        row.status,
        "summary":       row.summary,
        "files_written": row.files_written,
        "created_at":    row.created_at,
        "started_at":    row.started_at,
        "finished_at":   row.finished_at,
    }
    if include_steps:
        data["steps"] = [_step_to_dict(s) for s in row.steps]
    if include_messages:
        data["messages"] = [_message_to_dict(m) for m in row.messages]
    return data


def _step_to_dict(row: Step) -> dict:
    return {
        "index":  row.step_index,
        "action": row.action,
        "path":   row.path,
        "status": row.status,
        "result": row.result,
    }


def _message_to_dict(row: SessionMessage) -> dict:
    return {
        "id":            row.id,
        "role":          row.role,
        "content":       row.content,
        "files_written": row.files_written or [],
        "created_at":    row.created_at,
    }


def format_conversation(messages: list[dict], max_chars: int = 8000) -> str:
    """Prior turns for the plan prompt. Empty string if there is nothing to add."""
    blocks = []
    for m in messages:
        label = "Пользователь" if m.get("role") == "user" else "Агент"
        blocks.append(f"{label}:\n{m.get('content') or ''}")
    text = "\n\n".join(blocks).strip()
    if not text:
        return ""
    if len(text) > max_chars:
        text = "…\n" + text[-max_chars:]
    return f"## История переписки\n{text}"


class SessionStore:
    def __init__(self, db_path: str | Path = ":memory:"):
        self._engine = make_engine(db_path)
        self._Session = make_session_factory(self._engine)

    # ── Sessions ───────────────────────────────────────────────────────

    def create_session(
        self,
        project_root: str,
        task: str,
        model: str | None = None,
        routing_mode: str | None = None,
        title: str | None = None,
    ) -> str:
        session_id = _new_id()
        now = _now()
        row = AgentSession(
            id=session_id,
            project_root=str(project_root),
            title=(title or task).strip()[:60] or "untitled",
            task=task,
            model=model,
            routing_mode=routing_mode,
            status="running",
            files_written=[],
            memory_md="",
            created_at=now,
            started_at=now,
        )
        with self._Session() as db:
            db.add(row)
            db.commit()
        return session_id

    def mark_finished(
        self, session_id: str, status: str, summary: str | None, files_written: list[str],
    ) -> None:
        _validate_id(session_id)
        files = list(files_written or [])
        if status == "cancelled":
            reply = (summary or "").strip() or "Отменено."
        elif status == "rejected":
            reply = (summary or "").strip() or "Отклонено пользователем."
        elif status == "failed":
            reply = (summary or "").strip() or "Не удалось выполнить задачу."
        else:
            reply = (summary or "").strip()
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise SessionNotFound(session_id)
            row.status = status
            row.summary = summary
            row.files_written = files
            row.finished_at = _now()
            if reply:
                db.add(SessionMessage(
                    session_id=session_id, role="assistant", content=reply,
                    files_written=files, created_at=_now(),
                ))
            db.commit()

    def get_session(
        self, session_id: str, include_steps: bool = True, include_messages: bool = True,
    ) -> dict | None:
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            return (
                _session_to_dict(row, include_steps=include_steps, include_messages=include_messages)
                if row is not None else None
            )

    def list_sessions(self, project_root: str, limit: int = 50) -> list[dict]:
        key = normalize_project_root(project_root)
        with self._Session() as db:
            distinct = db.execute(select(AgentSession.project_root).distinct()).scalars().all()
            aliases = [p for p in distinct if normalize_project_root(p) == key]
            if not aliases:
                aliases = [str(project_root)]
            stmt = (
                select(AgentSession)
                .where(AgentSession.project_root.in_(aliases))
                .order_by(AgentSession.created_at.desc())
                .limit(limit)
            )
            rows = db.execute(stmt).scalars().all()
            return [_session_to_dict(r) for r in rows]

    def list_projects(self) -> list[dict]:
        """Distinct project roots that already have chats, newest activity first."""
        with self._Session() as db:
            stmt = (
                select(
                    AgentSession.project_root,
                    func.count().label("session_count"),
                    func.max(AgentSession.created_at).label("last_used"),
                )
                .group_by(AgentSession.project_root)
            )
            rows = db.execute(stmt).all()
        grouped: dict[str, dict] = {}
        for row in rows:
            key = normalize_project_root(row.project_root)
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = {
                    "project_root": row.project_root,
                    "session_count": int(row.session_count),
                    "last_used": row.last_used,
                }
                continue
            existing["session_count"] += int(row.session_count)
            if (row.last_used or "") > (existing["last_used"] or ""):
                existing["project_root"] = row.project_root
                existing["last_used"] = row.last_used
        return sorted(
            grouped.values(),
            key=lambda p: p["last_used"] or "",
            reverse=True,
        )

    def rename_session(self, session_id: str, title: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise SessionNotFound(session_id)
            row.title = title.strip()[:60] or row.title
            db.commit()

    def delete_session(self, session_id: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise SessionNotFound(session_id)
            db.delete(row)  # cascades to Step rows — see sessions/db.py's FK pragma
            db.commit()

    def reopen_session(
        self,
        session_id: str,
        task: str | None = None,
        model: str | None = None,
        routing_mode: str | None = None,
    ) -> None:
        """Mark an existing session running again (another task in the same
        conversation). Keeps memory_md and previously recorded steps."""
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise SessionNotFound(session_id)
            row.status = "running"
            row.finished_at = None
            if task is not None:
                row.task = task
            if model is not None:
                row.model = model
            if routing_mode is not None:
                row.routing_mode = routing_mode
            db.commit()

    # ── Steps ──────────────────────────────────────────────────────────

    def add_step(self, session_id: str, index: int, action: str, path: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            db.add(Step(
                session_id=session_id, step_index=index, action=action, path=path,
                status="running", created_at=_now(),
            ))
            db.commit()

    def update_step_status(self, session_id: str, index: int, status: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            stmt = select(Step).where(Step.session_id == session_id, Step.step_index == index)
            row = db.execute(stmt).scalars().first()
            if row is not None:
                row.status = status
                db.commit()

    def update_step_result(self, session_id: str, action: str, path: str, result: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            stmt = (
                select(Step)
                .where(Step.session_id == session_id, Step.action == action, Step.path == path)
                .order_by(Step.id.desc())
            )
            row = db.execute(stmt).scalars().first()
            if row is not None:
                row.result = result
                db.commit()

    def list_steps(self, session_id: str) -> list[dict]:
        _validate_id(session_id)
        with self._Session() as db:
            stmt = select(Step).where(Step.session_id == session_id).order_by(Step.step_index)
            rows = db.execute(stmt).scalars().all()
            return [_step_to_dict(r) for r in rows]

    # ── Messages (conversation turns) ──────────────────────────────────

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        files_written: list[str] | None = None,
    ) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            if db.get(AgentSession, session_id) is None:
                raise SessionNotFound(session_id)
            db.add(SessionMessage(
                session_id=session_id, role=role, content=content,
                files_written=list(files_written or []), created_at=_now(),
            ))
            db.commit()

    def add_user_turn(self, session_id: str, task: str) -> None:
        """Append a user message unless this exact prompt is already the last turn."""
        msgs = self.list_messages(session_id)
        if msgs and msgs[-1]["role"] == "user" and msgs[-1]["content"] == task:
            return
        self.add_message(session_id, "user", task)

    def list_messages(self, session_id: str) -> list[dict]:
        _validate_id(session_id)
        with self._Session() as db:
            stmt = select(SessionMessage).where(SessionMessage.session_id == session_id).order_by(SessionMessage.id)
            rows = db.execute(stmt).scalars().all()
            return [_message_to_dict(r) for r in rows]

    # ── Memory ─────────────────────────────────────────────────────────

    def read_memory(self, session_id: str) -> str:
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            return row.memory_md if row is not None else ""

    def write_memory(self, session_id: str, content: str) -> None:
        _validate_id(session_id)
        with self._Session() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise SessionNotFound(session_id)
            row.memory_md = content
            db.commit()


class MemoryStore(Protocol):
    def read_file(self, filename: str) -> str: ...
    def write_file(self, filename: str, content: str) -> None: ...


class SessionMemoryStore:
    """Session-scoped memory (agent_sessions.memory_md) with the MemoryStore
    interface used by Orchestrator._write_memory and context_layers.load_canon.
    """

    def __init__(self, store: SessionStore, session_id: str):
        self._store = store
        self._session_id = session_id

    def read_file(self, filename: str) -> str:
        if filename != "session.md":
            return ""
        return self._store.read_memory(self._session_id)

    def write_file(self, filename: str, content: str) -> None:
        if filename != "session.md":
            raise MemoryWriteDenied(f"'{filename}' is not in WRITABLE_MEMORY_FILES")
        self._store.write_memory(self._session_id, content)
