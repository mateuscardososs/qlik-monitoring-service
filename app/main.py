from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.orm import Session
from .database import Base, engine, get_db
from . import models, schemas, repo
from .qlik_client import QlikEngineClient
from .templates import kpi_update_message
from .whatsapp import send_text

app = FastAPI(title="Qlik → WhatsApp Notifier")

# cria tabelas automaticamente no dev
@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)

@app.get("/health")
def health(): return {"ok": True}

# ---- CRUD mínimo ----
@app.post("/users")
def create_user(payload: schemas.UserCreate, db: Session = Depends(get_db)):
    return repo.create_user(db, payload)

@app.post("/dashboards")
def create_dashboard(payload: schemas.DashboardCreate, db: Session = Depends(get_db)):
    return repo.create_dashboard(db, payload)

@app.post("/subscriptions")
def create_subscription(payload: schemas.SubscriptionCreate, db: Session = Depends(get_db)):
    # valida FK existentes
    if not db.get(models.User, payload.user_id):
        raise HTTPException(400, "user_id inválido")
    if not db.get(models.Dashboard, payload.dashboard_id):
        raise HTTPException(400, "dashboard_id inválido")
    return repo.create_subscription(db, payload)

# ---- disparo de envio por dashboard ----
@app.post("/send/{dashboard_name}")
async def send_dashboard(dashboard_name: str, db: Session = Depends(get_db)):
    dash = repo.get_dashboard_by_name(db, dashboard_name)
    if not dash:
        raise HTTPException(404, "Dashboard não encontrado")

    # 1) Ler KPI do Qlik (pego o primeiro objeto da lista como exemplo)
    obj = (dash.objects or [{}])[0]
    object_id = obj.get("id")
    q = QlikEngineClient()
    kpi_nome, kpi_valor = q.read_kpi_value(object_id)
    body = kpi_update_message(dash.name, kpi_nome, kpi_valor)

    # 2) Destinatários: ADMINs (sempre) + inscritos (Subscription)
    admins = repo.get_admins(db)
    subs = repo.get_subscribers_for_dashboard(db, dash.id)
    recipients = {}
    for u in admins + subs:
        recipients[u.phone_e164] = u  # dedup

    if not recipients:
        raise HTTPException(403, "Nenhum destinatário autorizado/inscrito")

    # 3) Enviar e logar
    results = []
    for phone, user in recipients.items():
        try:
            res = await send_text(phone, body)
            msg_id = (res.get("messages") or [{}])[0].get("id")
            repo.log_send(db, user_id=user.id, dash_id=dash.id, status="SENT", provider_id=msg_id, payload=res)
            results.append({"phone": phone, "status": "SENT", "id": msg_id})
        except Exception as e:
            repo.log_send(db, user_id=user.id, dash_id=dash.id, status="ERROR", provider_id=None, payload={"error": str(e)})
            results.append({"phone": phone, "status": "ERROR", "error": str(e)})

    # 4) Snapshot simples do KPI (opcional)
    snap = models.Snapshot(dashboard_id=dash.id, metric=kpi_nome, value=(kpi_valor if isinstance(kpi_valor, (int, float)) else None))
    db.add(snap); db.commit()
    return {"dashboard": dash.name, "kpi": {"name": kpi_nome, "value": kpi_valor}, "sent": results}
