from sqlalchemy.orm import Session
from sqlalchemy import select
from . import models
from .schemas import UserCreate, DashboardCreate, SubscriptionCreate  # <- importe direto

def create_user(db: Session, payload: UserCreate) -> models.User:
    u = models.User(phone_e164=payload.phone_e164, name=payload.name, role=payload.role)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u

def create_dashboard(db: Session, payload: DashboardCreate) -> models.Dashboard:
    d = models.Dashboard(
        name=payload.name,
        qlik_app_id=payload.qlik_app_id,
        objects=[o.model_dump() for o in payload.objects],
        filters=payload.filters,
    )
    db.add(d)
    db.commit()
    db.refresh(d)
    return d

def create_subscription(db: Session, payload: SubscriptionCreate) -> models.Subscription:
    s = models.Subscription(
        user_id=payload.user_id,
        dashboard_id=payload.dashboard_id,
        schedule=payload.schedule,
        thresholds=payload.thresholds,
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    return s

def get_dashboard_by_name(db: Session, name: str) -> models.Dashboard | None:
    return db.execute(select(models.Dashboard).where(models.Dashboard.name == name)).scalars().first()

def get_admins(db: Session) -> list[models.User]:
    return list(db.execute(select(models.User).where(models.User.role == "ADMIN")).scalars())

def get_subscribers_for_dashboard(db: Session, dashboard_id: int) -> list[models.User]:
    q = (
        select(models.User)
        .join(models.Subscription, models.Subscription.user_id == models.User.id)
        .where(models.Subscription.dashboard_id == dashboard_id)
    )
    return list(db.execute(q).scalars())

def log_send(db: Session, user_id: int | None, dash_id: int | None, status: str, provider_id: str | None, payload: dict | None):
    entry = models.SendLog(
        user_id=user_id,
        dashboard_id=dash_id,
        status=status,
        provider_id=provider_id,
        payload=payload,
    )
    db.add(entry)
    db.commit()
