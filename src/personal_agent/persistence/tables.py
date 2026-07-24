"""SQLAlchemy mappings for the V1 SQLite schema."""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from personal_agent.domain.enums import ExecutionMode, MemoryStatus, RunStatus


def _enum_values(enum_type: type[ExecutionMode | MemoryStatus | RunStatus]) -> list[str]:
    return [item.value for item in enum_type]


class Base(DeclarativeBase):
    pass


class SessionTable(Base):
    __tablename__ = "sessions"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MessageTable(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant', 'tool')", name="ck_messages_role"),
        Index("idx_messages_session", "user_id", "session_id", "created_at"),
    )

    message_id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SessionSummaryTable(Base):
    __tablename__ = "session_summaries"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    source_until_message_id: Mapped[str | None] = mapped_column(String)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserMemoryTable(Base):
    __tablename__ = "user_memories"
    __table_args__ = (
        Index(
            "idx_active_memory_key",
            "user_id",
            "memory_key",
            unique=True,
            sqlite_where=text("status = 'active'"),
        ),
    )

    memory_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    memory_key: Mapped[str] = mapped_column(String, nullable=False)
    memory_value: Mapped[str] = mapped_column(Text, nullable=False)
    source_message_id: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    importance: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[MemoryStatus] = mapped_column(
        Enum(
            MemoryStatus,
            values_callable=_enum_values,
            native_enum=False,
            create_constraint=True,
        ),
        nullable=False,
    )
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_by: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MemoryEventTable(Base):
    __tablename__ = "memory_events"

    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    memory_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RunTable(Base):
    __tablename__ = "runs"
    __table_args__ = (UniqueConstraint("input_message_id", name="uq_runs_input_message_id"),)

    run_id: Mapped[str] = mapped_column(String, primary_key=True)
    input_message_id: Mapped[str] = mapped_column(String, nullable=False)
    output_message_id: Mapped[str | None] = mapped_column(String)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    execution_mode: Mapped[ExecutionMode] = mapped_column(
        Enum(
            ExecutionMode,
            values_callable=_enum_values,
            native_enum=False,
            create_constraint=True,
        ),
        nullable=False,
    )
    skill_name: Mapped[str | None] = mapped_column(String)
    skill_version: Mapped[str | None] = mapped_column(String)
    skill_hash: Mapped[str | None] = mapped_column(String)
    status: Mapped[RunStatus] = mapped_column(
        Enum(
            RunStatus,
            values_callable=_enum_values,
            native_enum=False,
            create_constraint=True,
        ),
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApprovalRequestTable(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied', 'expired')",
            name="ck_approval_requests_status",
        ),
    )

    approval_id: Mapped[str] = mapped_column(String, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    resource_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
