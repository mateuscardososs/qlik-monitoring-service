from fastapi import FastAPI, HTTPException
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from .settings import settings
from .qlik_client import QlikEngineClient
from .templates import kpi_update_message
from .whatsapp import send_text
from .perms import can_receive

app = FastAPI(title="Qlik → WhatsApp Notifier")

SCHED = AsyncIOScheduler()
SCHED.start()

# exemplo de agenda: envia às 9h de dias úteis
SCHED.add_job(
    func=lambda: None,  # placeholder; vamos expor um endpoint manual também
    trigger="cron", day_of_week="mon-fri", hour=9, minute=0
)

@app.get("/health")
def health(): return {"ok": True}

@app.post("/send/{dashboard}")
async def send_dashboard(dashboard: str):
    # 1) Ler KPI no Qlik
    q = QlikEngineClient()
    kpi_nome, kpi_valor = q.read_kpi_value(settings.QLIK_OBJECT_ID)
    body = kpi_update_message("Painel Principal", kpi_nome, kpi_valor)

    # 2) Lista de destinatários = união dos papéis
    targets = set()
    targets |= set(settings.ADMIN_PHONES.split(","))
    targets |= set((settings.MANAGER_PHONES or "").split(","))
    targets |= set((settings.SUBSCRIBER_PHONES or "").split(","))
    targets = {t.strip() for t in targets if t.strip()}

    # 3) Enviar apenas para quem tem permissão
    results = []
    for phone in targets:
        if not can_receive(phone, dashboard):
            continue
        try:
            res = await send_text(phone, body)
            results.append({"phone": phone, "status": "SENT", "id": res.get("messages", [{}])[0].get("id")})
        except Exception as e:
            results.append({"phone": phone, "status": "ERROR", "error": str(e)})

    if not results:
        raise HTTPException(status_code=403, detail="Ninguém autorizado para este dashboard")
    return {"dashboard": dashboard, "sent": results}
