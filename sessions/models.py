"""
SQLAlchemy models for session persistence.

One AgentSession = one conversation (many user/assistant turns). Steps are
internal READ/WRITE/VALIDATE/MCP actions and are not the user-facing history.
"""

from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class AgentSession(Base):
    __tablename__ = "agent_sessions"

    id:            Mapped[str] = mapped_column(primary_key=True)  # "20260824-231400-a1b2c3"
    project_root:  Mapped[str]
    title:         Mapped[str]
    task:          Mapped[str]
    model:         Mapped[str | None] = mapped_column(default=None)
    routing_mode:  Mapped[str | None] = mapped_column(default=None)
    status:        Mapped[str] = mapped_column(default="running")  # running|succeeded|failed|cancelled
    summary:       Mapped[str | None] = mapped_column(default=None)
    files_written: Mapped[list[str]] = mapped_column(JSON, default=list)
    memory_md:     Mapped[str] = mapped_column(default="")  # freeform memory, written by the LLM
    created_at:    Mapped[str]
    started_at:    Mapped[str | None] = mapped_column(default=None)
    finished_at:   Mapped[str | None] = mapped_column(default=None)

    steps: Mapped[list["Step"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="Step.step_index",
    )
    messages: Mapped[list["SessionMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="SessionMessage.id",
    )


class Step(Base):
    __tablename__ = "agent_steps"

    id:          Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id:  Mapped[str] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    step_index:  Mapped[int]
    action:      Mapped[str]  # READ|WRITE|VALIDATE|MCP
    path:        Mapped[str]
    status:      Mapped[str] = mapped_column(default="running")  # running|ok|failed|skipped
    result:      Mapped[str | None] = mapped_column(default=None)
    created_at:  Mapped[str]

    session: Mapped["AgentSession"] = relationship(back_populates="steps")


class SessionMessage(Base):
    __tablename__ = "agent_messages"

    id:            Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id:    Mapped[str] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    role:          Mapped[str]  # user | assistant
    content:       Mapped[str]
    files_written: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at:    Mapped[str]

    session: Mapped["AgentSession"] = relationship(back_populates="messages")
