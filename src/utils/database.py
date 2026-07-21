from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, func
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for ORM models."""


class Panel(Base):
    """Represents a monitored Qlik panel backed by a .qvf file."""

    __tablename__ = "panels"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    qlik_app_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # ✅ NEW: optional JSON config for per-panel engine selections/filters
    # Example:
    # {"selections":[{"field":"Ano","values":["2024"]},{"field":"Região","values":["Nordeste"]}]}
    filter_config: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)

    min_permission_level: Mapped[Optional[str]] = mapped_column(
        String(16),
        nullable=True,
        comment="Exige nivel minimo por painel; fallback DEFAULT_MIN_PERMISSION",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        onupdate=func.now(),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    notifications_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    schedule_cron: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="Ex: '0 8 * * *' para 8h todo dia")
    last_scheduled_notification_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    hash: Mapped["PanelHash"] = relationship(
        back_populates="panel",
        cascade="all, delete-orphan",
        uselist=False,
    )
    snapshot: Mapped["PanelSnapshot"] = relationship(
        back_populates="panel",
        cascade="all, delete-orphan",
        uselist=False,
    )
    semantic_snapshot: Mapped["PanelSemanticSnapshot"] = relationship(
        back_populates="panel",
        cascade="all, delete-orphan",
        uselist=False,
    )
    permissions = relationship(
        "ContactPanelPermission",
        back_populates="panel",
        cascade="all, delete-orphan",
    )
    notification_rule: Mapped["PanelNotificationRule"] = relationship(
        "PanelNotificationRule",
        back_populates="panel",
        cascade="all, delete-orphan",
        uselist=False,
    )
    panel_objects: Mapped[list["PanelObject"]] = relationship(
        "PanelObject",
        back_populates="panel",
        cascade="all, delete-orphan",
    )


class PanelHash(Base):
    """Stores the latest known SHA256 hash for a panel file."""

    __tablename__ = "panel_hashes"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id"), unique=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    panel: Mapped[Panel] = relationship(back_populates="hash")


class PanelSnapshot(Base):
    """Persists the latest JSON snapshot for diff calculations."""

    __tablename__ = "panel_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id"), unique=True, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    panel: Mapped[Panel] = relationship(back_populates="snapshot")


class PanelSemanticSnapshot(Base):
    """Persists the latest semantic snapshot captured via Qlik Engine."""

    __tablename__ = "panel_semantic_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id"), unique=True, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    panel: Mapped[Panel] = relationship("Panel", back_populates="semantic_snapshot")


class Contact(Base):
    """Registered contacts with phone (E.164) and/or email."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone_e164: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, unique=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True, index=True)
    role: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    department: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    preferred_channel: Mapped[str] = mapped_column(String(20), nullable=False, server_default="both", default="both")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        onupdate=func.now(),
    )

    permissions = relationship(
        "ContactPanelPermission",
        back_populates="contact",
        cascade="all, delete-orphan",
    )


class ContactPanelPermission(Base):
    """Permission level granted to a contact for a given panel."""

    __tablename__ = "contact_panel_permissions"
    __table_args__ = (UniqueConstraint("contact_id", "panel_id", name="uq_contact_panel"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), nullable=False)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id"), nullable=False)
    permission_level: Mapped[str] = mapped_column(String(16), nullable=False)
    summary_mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default="full", default="full")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)

    contact: Mapped[Contact] = relationship(back_populates="permissions")
    panel: Mapped[Panel] = relationship(back_populates="permissions")


class PanelNotificationRule(Base):
    """Defines how often a panel should be notified, independent of diffs."""

    __tablename__ = "panel_notification_rules"
    # Alguns bancos antigos podem ter sido criados sem coluna id; usamos panel_id como PK.
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id"), primary_key=True)
    frequency: Mapped[str] = mapped_column(String(32), nullable=False)
    last_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    interval_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    object_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, server_default="both", default="both")
    cron_expression: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    notifications_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    send_if_no_change: Mapped[Optional[bool]] = mapped_column(
        Boolean, nullable=True, server_default="false", default=False
    )

    panel: Mapped[Panel] = relationship(back_populates="notification_rule")


class PanelObject(Base):
    """Semantic configuration for Qlik objects belonging to a panel."""

    __tablename__ = "panel_objects"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panels.id", ondelete="CASCADE"), nullable=False)
    object_id: Mapped[str] = mapped_column(String(255), nullable=False)
    object_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    position: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    last_read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_value: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    panel: Mapped[Panel] = relationship("Panel", back_populates="panel_objects")


class AdminUser(Base):
    """Internal administrator allowed to access the web admin."""

    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        onupdate=func.now(),
    )


class NotificationDelivery(Base):
    """Auditable delivery attempt for WhatsApp/e-mail notifications."""

    __tablename__ = "notification_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[Optional[int]] = mapped_column(ForeignKey("panels.id"), nullable=True, index=True)
    panel_object_id: Mapped[Optional[int]] = mapped_column(ForeignKey("panel_objects.id"), nullable=True)
    contact_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contacts.id"), nullable=True, index=True)
    rule_panel_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    reference_period: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    dedup_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, unique=True, index=True)
    trigger_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    original_filter_config: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    resolved_filter_config: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    applied_selections: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    dedup_reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    provider_response: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    panel: Mapped[Optional[Panel]] = relationship("Panel")
    contact: Mapped[Optional[Contact]] = relationship("Contact")
    panel_object: Mapped[Optional[PanelObject]] = relationship("PanelObject")


class NotificationControl(Base):
    """Singleton controlling automatic notifications while the system is configured."""

    __tablename__ = "notification_controls"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    notifications_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class SystemRun(Base):
    """Last/previous executions for long-running internal processes."""

    __tablename__ = "system_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    process_name: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _ensure_sqlite_directory(database_url: str) -> None:
    if not database_url.startswith("sqlite"):
        return
    if ":///" not in database_url:
        return
    raw_path = database_url.split("sqlite:///", 1)[-1]
    if not raw_path:
        return
    db_path = Path(raw_path)
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)


def init_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Initialise the SQLAlchemy engine and session factory once."""
    global _engine, _SessionLocal
    if _engine is not None:
        return _engine

    _ensure_sqlite_directory(database_url)

    connect_args: dict[str, Any] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    _engine = create_engine(
        database_url,
        future=True,
        connect_args=connect_args,
        pool_pre_ping=True,
        echo=echo,
    )
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True, autoflush=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database engine not initialised. Call init_engine first.")
    return _engine


def get_session() -> Session:
    if _SessionLocal is None:
        raise RuntimeError("Session factory not initialised. Call init_engine first.")
    return _SessionLocal()


def create_all() -> None:
    """Create database tables for all models."""
    engine = get_engine()
    Base.metadata.create_all(bind=engine)


def init_db(database_url: str, *, echo: bool = False) -> Engine:
    """Convenience helper used by scripts to initialise database + metadata."""
    engine = init_engine(database_url, echo=echo)
    create_all()
    return engine
