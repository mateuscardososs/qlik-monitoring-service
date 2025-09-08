from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select

from .database import Base, engine, get_db
from . import models, repo
from .schemas import UserCreate, DashboardCreate, SubscriptionCreate
from .templates import kpi_update_message
from .settings import settings

app = FastAPI(title="Qlik → WhatsApp Notifier")

@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)

@app.get("/health")
def health():
    return {"ok": True}

# ---------- Users ----------
@app.post("/users")
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    try:
        user = repo.create_user(db, payload)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="phone_e164 já cadastrado")
    return jsonable_encoder({"id": user.id, "phone_e164": user.phone_e164, "name": user.name, "role": user.role})

@app.get("/users")
def list_users(db: Session = Depends(get_db)):
    users = list(db.execute(select(models.User)).scalars())
    return [{"id": u.id, "phone_e164": u.phone_e164, "name": u.name, "role": u.role} for u in users]

# ---------- Dashboards ----------
@app.post("/dashboards")
def create_dashboard(payload: DashboardCreate, db: Session = Depends(get_db)):
    dash = repo.create_dashboard(db, payload)
    return jsonable_encoder({
        "id": dash.id,
        "name": dash.name,
        "qlik_app_id": dash.qlik_app_id,
        "objects": dash.objects,
        "filters": dash.filters,
    })

@app.get("/dashboards")
def list_dashboards(db: Session = Depends(get_db)):
    dashes = list(db.execute(select(models.Dashboard)).scalars())
    return [{"id": d.id, "name": d.name, "qlik_app_id": d.qlik_app_id, "objects": d.objects} for d in dashes]

# ---------- Subscriptions ----------
@app.post("/subscriptions")
def create_subscription(payload: SubscriptionCreate, db: Session = Depends(get_db)):
    if not db.get(models.User, payload.user_id):
        raise HTTPException(status_code=400, detail="user_id inválido")
    if not db.get(models.Dashboard, payload.dashboard_id):
        raise HTTPException(status_code=400, detail="dashboard_id inválido")
    sub = repo.create_subscription(db, payload)
    return jsonable_encoder({
        "id": sub.id,
        "user_id": sub.user_id,
        "dashboard_id": sub.dashboard_id,
        "schedule": sub.schedule,
        "thresholds": sub.thresholds,
    })

# ---------- Send ----------
@app.post("/send/{dashboard_name}")
async def send_dashboard(
    dashboard_name: str,
    db: Session = Depends(get_db),
    objects: str | None = Query(None, description="lista de object_ids separados por vírgula para filtrar"),
):
    dash = repo.get_dashboard_by_name(db, dashboard_name)
    if not dash:
        raise HTTPException(status_code=404, detail="Dashboard não encontrado")

    # Subset de objetos se ?objects=OID1,OID2...
    selected_ids: set[str] | None = None
    if objects:
        selected_ids = set([o.strip() for o in objects.split(",") if o.strip()])

    from .qlik_client import QlikEngineClient
    q = QlikEngineClient(app_id=dash.qlik_app_id)

    # Lê KPIs
    items: list[dict] = []
    for obj in (dash.objects or []):
        oid = obj.get("id")
        if not oid:
            continue
        if selected_ids and oid not in selected_ids:
            continue
        name, value = q.read_kpi_value(oid)
        title = obj.get("alias") or name or oid
        items.append({
            "title": title,
            "value": value,
            "sheet_id": obj.get("sheet_id"),
            "format": obj.get("format"),
        })

    if not items:
        raise HTTPException(status_code=400, detail="Nenhum objeto válido para enviar")

    # Mensagem
    body = kpi_update_message(dash.name, items, settings.QLIK_HOST, dash.qlik_app_id)

    # Destinatários: ADMIN + inscritos (sem duplicar)
    admins = repo.get_admins(db)
    subs = repo.get_subscribers_for_dashboard(db, dash.id)
    recipients: dict[str, models.User] = {u.phone_e164: u for u in admins + subs}
    if not recipients:
        raise HTTPException(status_code=403, detail="Nenhum destinatário autorizado/inscrito")

    # Enviar WhatsApp e logar
    results = []
    from .whatsapp import send_text
    for phone, user in recipients.items():
        try:
            res = await send_text(phone, body)
            msg_id = (res.get("messages") or [{}])[0].get("id")
            repo.log_send(db, user_id=user.id, dash_id=dash.id, status="SENT", provider_id=msg_id, payload=res)
            results.append({"phone": phone, "status": "SENT", "id": msg_id})
        except Exception as e:
            repo.log_send(db, user_id=user.id, dash_id=dash.id, status="ERROR", provider_id=None, payload={"error": str(e)})
            results.append({"phone": phone, "status": "ERROR", "error": str(e)})

    # Snapshots por KPI
    for it in items:
        val = it["value"]
        db.add(models.Snapshot(
            dashboard_id=dash.id,
            metric=it["title"],
            value=(float(val) if isinstance(val, (int, float)) or (isinstance(val, str) and val.replace('.','',1).isdigit()) else None),
        ))
    db.commit()

    return jsonable_encoder({
        "dashboard": dash.name,
        "kpis": [{"name": it["title"], "value": it["value"]} for it in items],
        "sent": results,
    })

# ---------- Debug ----------
@app.get("/debug/whatsapp")
async def debug_whatsapp(to: str, text: str = "teste"):
    from .whatsapp import send_text
    return await send_text(to, text)

@app.get("/debug/qlik/{object_id}")
def debug_qlik(object_id: str, dashboard_name: str | None = None, db: Session = Depends(get_db)):
    from .qlik_client import QlikEngineClient
    app_id = None
    if dashboard_name:
        dash = repo.get_dashboard_by_name(db, dashboard_name)
        if not dash:
            raise HTTPException(status_code=404, detail="Dashboard não encontrado")
        app_id = dash.qlik_app_id
    q = QlikEngineClient(app_id=app_id)
    name, value = q.read_kpi_value(object_id)
    return {"object_id": object_id, "name": name, "value": value}
