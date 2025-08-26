from sqlalchemy.orm import Session
from sqlalchemy import select
from . import models, schemas

def create_user(db: Session, data: schemas.UserCreate) -> models.User:
    user = models.User(phone_e164=data.phone_e164, name=data.name, role=data.role)
    db.add(user); db.commit(); db.refresh(user); return user

def create_dashboard(db: Session, data: schemas.DashboardCreate) -> models.Dashboard:
    dash = models.Dashboard(name=data.name, qlik_app_id=data.qlik_app_id, objects=data.objects, filters=data.filters)
    db.add(dash); db.commit(); db.refresh(dash); return dash

def create_subscription(db: Session, data: schemas.SubscriptionCreate) -> models.Subscription:
    sub = models.Subscription(**data.model_dump())
    db.add(sub); db.commit(); db.refresh(sub); return sub

def get_dashboard_by_name(db: Session, name: str) -> models.Dashboard | None:
    return db.execute(select(models.Dashboard).where(models.Dashboard.name==name)).scalar_one_or_none()

def get_admins(db: Session) -> list[models.User]:
    return list(db.execute(select(models.User).where(models.User.role=="ADMIN")).scalars())

def get_subscribers_for_dashboard(db: Session, dash_id: int) -> list[models.User]:
    q = (select(models.User)
         .join(models.Subscription, models.Subscription.user_id==models.User.id)
            .where(models.Subscription.dashboard_id==dash_id))
    return list(db.execute(q).scalars())

def log_send(db: Session, user_id: int | None, dash_id: int | None, status: str, provider_id: str | None, payload: dict | None):
    log = models.SendLog(user_id=user_id, dashboard_id=dash_id, status=status, provider_msg_id=provider_id, payload=payload)
    db.add(log); db.commit()
