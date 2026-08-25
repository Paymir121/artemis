"""Engine/session-factory setup for the sessions SQLite database."""

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from sessions.models import Base

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = _PROJECT_ROOT / "artemis.sqlite3"


def make_engine(db_path: str | Path = ":memory:"):
    # check_same_thread=False: api/server.py reads from the event-loop thread
    # while run_agent() writes from the executor thread. StaticPool keeps a
    # :memory: database shared across those connections (SQLAlchemy's default
    # for sqlite:///:memory: — made explicit so a future pool change can't
    # silently give each connection an empty database).
    kwargs: dict = {
        "future": True,
        "connect_args": {"check_same_thread": False},
    }
    if str(db_path) == ":memory:":
        url = "sqlite:///:memory:"
        kwargs["poolclass"] = StaticPool
    else:
        url = "sqlite:///" + Path(db_path).resolve().as_posix()
    engine = create_engine(url, **kwargs)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record) -> None:
        # Required on every connection — SQLite ignores FK constraints
        # (including ON DELETE CASCADE) unless this is set per-connection.
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return engine


def make_session_factory(engine):
    return sessionmaker(bind=engine, future=True, expire_on_commit=False)
