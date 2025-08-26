from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, Integer, Text, DateTime, ForeignKey, JSON, Enum, Float, func
from .database import Base

RoleEnum = Enum("ADMIN", "MANAGER", "SUBSCRIBER", name="role_enum")

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone_e164: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(RoleEnum, nullable=False)
    subscriptions: Mapped[list["Subscription"]] = relationship(back_populates="user")

class Dashboard(Base):
    __tablename__ = "dashboards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    qlik_app_id: Mapped[str] = mapped_column(Text, nullable=False)
    objects: Mapped[dict] = mapped_column(JSON, nullable=False)  # ex.: [{"id":"KPI_VENDAS","type":"kpi"}]
    filters: Mapped[dict | None] = mapped_column(JSON)
    subscriptions: Mapped[list["Subscription"]] = relationship(back_populates="dashboard")

class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    dashboard_id: Mapped[int] = mapped_column(ForeignKey("dashboards.id"), nullable=False)
    schedule: Mapped[str | None] = mapped_column(Text)   # cron ou "on_reload"
    thresholds: Mapped[dict | None] = mapped_column(JSON)

    user: Mapped["User"] = relationship(back_populates="subscriptions")
    dashboard: Mapped["Dashboard"] = relationship(back_populates="subscriptions")

class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dashboard_id: Mapped[int] = mapped_column(ForeignKey("dashboards.id"), nullable=False)
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    captured_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class SendLog(Base):
    __tablename__ = "send_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    dashboard_id: Mapped[int | None] = mapped_column(ForeignKey("dashboards.id"))
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # SENT/ERROR
    provider_msg_id: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now())
