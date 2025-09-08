from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Float
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import JSONB
from .database import Base

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    phone_e164 = Column(String(32), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    role = Column(String(32), nullable=False, index=True)  # ADMIN | MANAGER | SUBSCRIBER
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Dashboard(Base):
    __tablename__ = "dashboards"
    id = Column(Integer, primary_key=True)
    name = Column(String(150), nullable=False, unique=True, index=True)
    qlik_app_id = Column(Text, nullable=False)
    # objects: lista de dicts: {id, sheet_id?, alias?, format?}
    objects = Column(JSONB, nullable=False, server_default="[]")
    filters = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Subscription(Base):
    __tablename__ = "subscriptions"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    dashboard_id = Column(Integer, ForeignKey("dashboards.id", ondelete="CASCADE"), nullable=False)
    schedule = Column(String(80), nullable=True)  # opcional, se quiser CRON/APS
    thresholds = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")
    dashboard = relationship("Dashboard")

class SendLog(Base):
    __tablename__ = "send_log"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    dashboard_id = Column(Integer, ForeignKey("dashboards.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(32), nullable=False)  # SENT | ERROR
    provider_id = Column(String(120), nullable=True)
    payload = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Snapshot(Base):
    __tablename__ = "snapshots"
    id = Column(Integer, primary_key=True)
    dashboard_id = Column(Integer, ForeignKey("dashboards.id", ondelete="CASCADE"), nullable=False)
    metric = Column(String(150), nullable=False)
    value = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
