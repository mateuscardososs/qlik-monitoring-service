from __future__ import annotations
from sqlalchemy.orm import Session
from sqlalchemy import select, and_
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException

from . import models, schemas


# ---------- Helpers ----------
def _safe_commit(db: Session):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise


# =========================
# Users
# =========================
def create_user(db: Session, payload: schemas.UserCreate) -> models.User:
    # Idempotente pelo phone_e164 (unique)
    existing = db.execute(
        select(models.User).where(models.User.phone_e164 == payload.phone_e164)
    ).scalar_one_or_none()
    if existing:
        return existing

    user = models.User(
        phone_e164=payload.phone_e164,
        name=payload.name,
        role=payload.role.value if hasattr(payload.role, "value") else payload.role,
    )
    db.add(user)
    _safe_commit(db)
    db.refresh(user)
    return user


def list_users(db: Session) -> list[models.User]:
    return db.execute(select(models.User).order_by(models.User.id)).scalars().all()


# =========================
# Qlik App
# =========================
def create_app(db: Session, payload: schemas.QlikAppCreate) -> models.QlikApp:
    # Idempotente por app_id (unique)
    existing = db.execute(
        select(models.QlikApp).where(models.QlikApp.app_id == payload.app_id)
    ).scalar_one_or_none()
    if existing:
        return existing

    app = models.QlikApp(name=payload.name, app_id=payload.app_id)
    db.add(app)
    _safe_commit(db)
    db.refresh(app)
    return app


def list_apps(db: Session) -> list[models.QlikApp]:
    return db.execute(select(models.QlikApp).order_by(models.QlikApp.id)).scalars().all()


# =========================
# Qlik Sheet
# =========================
def create_sheet(db: Session, payload: schemas.QlikSheetCreate) -> models.QlikSheet:
    app: models.QlikApp | None = db.get(models.QlikApp, payload.app_db_id)
    if not app:
        raise HTTPException(status_code=404, detail="App não encontrado.")

    # Unique (app_db_id, sheet_id)
    existing = db.execute(
        select(models.QlikSheet).where(
            and_(
                models.QlikSheet.app_id_fk == payload.app_db_id,
                models.QlikSheet.sheet_id == payload.sheet_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing

    sheet = models.QlikSheet(
        app_id_fk=payload.app_db_id,
        sheet_id=payload.sheet_id,
        title=payload.title,
    )
    db.add(sheet)
    _safe_commit(db)
    db.refresh(sheet)
    return sheet


def list_sheets(db: Session) -> list[models.QlikSheet]:
    return db.execute(select(models.QlikSheet).order_by(models.QlikSheet.id)).scalars().all()


# =========================
# Qlik Object
# =========================
def create_object(db: Session, payload: schemas.QlikObjectCreate) -> models.QlikObject:
    sheet: models.QlikSheet | None = db.get(models.QlikSheet, payload.sheet_db_id)
    if not sheet:
        raise HTTPException(status_code=404, detail="Sheet não encontrado.")

    # Unique (sheet_db_id, object_id)
    existing = db.execute(
        select(models.QlikObject).where(
            and_(
                models.QlikObject.sheet_id_fk == payload.sheet_db_id,
                models.QlikObject.object_id == payload.object_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing

    obj = models.QlikObject(
        sheet_id_fk=payload.sheet_db_id,
        object_id=payload.object_id,
        title=payload.title,
    )
    db.add(obj)
    _safe_commit(db)
    db.refresh(obj)
    return obj


def list_objects(db: Session) -> list[models.QlikObject]:
    return db.execute(select(models.QlikObject).order_by(models.QlikObject.id)).scalars().all()


# =========================
# Subscription
# =========================
def create_subscription(db: Session, payload: schemas.SubscriptionCreate) -> models.Subscription:
    user = db.get(models.User, payload.user_id_fk)
    if not user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    obj = db.get(models.QlikObject, payload.object_id_fk)
    if not obj:
        raise HTTPException(status_code=404, detail="Objeto não encontrado.")

    # Unique (user_id_fk, object_id_fk, channel)
    existing = db.execute(
        select(models.Subscription).where(
            and_(
                models.Subscription.user_id_fk == payload.user_id_fk,
                models.Subscription.object_id_fk == payload.object_id_fk,
                models.Subscription.channel
                == (payload.channel.value if hasattr(payload.channel, "value") else payload.channel),
            )
        )
    ).scalar_one_or_none()
    if existing:
        # Se estiver desativada e o payload pede active=True, reativa
        if payload.active and not existing.active:
            existing.active = True
            _safe_commit(db)
            db.refresh(existing)
        return existing

    sub = models.Subscription(
        user_id_fk=payload.user_id_fk,
        object_id_fk=payload.object_id_fk,
        channel=payload.channel.value if hasattr(payload.channel, "value") else payload.channel,
        active=payload.active,
    )
    db.add(sub)
    _safe_commit(db)
    db.refresh(sub)
    return sub


def list_subscriptions(db: Session) -> list[models.Subscription]:
    return db.execute(select(models.Subscription).order_by(models.Subscription.id)).scalars().all()


# =========================
# Join útil para /qlik/read
# =========================
def get_object_joined(db: Session, object_db_id: int):
    obj = db.get(models.QlikObject, object_db_id)
    if not obj:
        return None
    sheet = db.get(models.QlikSheet, obj.sheet_id_fk) if obj else None
    app = db.get(models.QlikApp, sheet.app_id_fk) if sheet else None
    return (obj, sheet, app)
