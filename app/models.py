from __future__ import annotations
from sqlalchemy import (
    Column, Integer, String, DateTime, Boolean,
    ForeignKey, func, UniqueConstraint
)
from sqlalchemy.orm import relationship, Mapped
from .database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = Column(Integer, primary_key=True)
    phone_e164: Mapped[str] = Column(String(20), nullable=False, unique=True, index=True)
    name: Mapped[str] = Column(String(200), nullable=False)
    role: Mapped[str] = Column(String(20), nullable=False, default="SUBSCRIBER")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    subscriptions = relationship(
        "Subscription",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class QlikApp(Base):
    __tablename__ = "qlik_apps"

    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(200), nullable=False)
    app_id: Mapped[str] = Column(String(100), nullable=False, unique=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    sheets = relationship(
        "QlikSheet",
        back_populates="app",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class QlikSheet(Base):
    __tablename__ = "qlik_sheets"
    __table_args__ = (UniqueConstraint("app_id_fk", "sheet_id", name="uq_app_sheet"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    app_id_fk: Mapped[int] = Column(Integer, ForeignKey("qlik_apps.id", ondelete="CASCADE"), nullable=False, index=True)
    sheet_id: Mapped[str] = Column(String(100), nullable=False)
    title: Mapped[str] = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    app = relationship("QlikApp", back_populates="sheets")
    objects = relationship(
        "QlikObject",
        back_populates="sheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class QlikObject(Base):
    __tablename__ = "qlik_objects"
    __table_args__ = (UniqueConstraint("sheet_id_fk", "object_id", name="uq_sheet_object"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    sheet_id_fk: Mapped[int] = Column(Integer, ForeignKey("qlik_sheets.id", ondelete="CASCADE"), nullable=False, index=True)
    object_id: Mapped[str] = Column(String(100), nullable=False)
    title: Mapped[str] = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    sheet = relationship("QlikSheet", back_populates="objects")
    subscriptions = relationship(
        "Subscription",
        back_populates="qlik_object",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("user_id_fk", "object_id_fk", "channel", name="uq_user_object_channel"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    user_id_fk: Mapped[int] = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    object_id_fk: Mapped[int] = Column(Integer, ForeignKey("qlik_objects.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = Column(String(30), nullable=False, default="WHATSAPP")
    active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user = relationship("User", back_populates="subscriptions")
    qlik_object = relationship("QlikObject", back_populates="subscriptions")
