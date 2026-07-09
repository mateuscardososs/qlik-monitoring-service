from dotenv import load_dotenv
load_dotenv()

from pprint import pprint
import os

from utils.database import init_engine, get_session
from qlik.engine_client import QlikEngineClient
from qlik.panel_metrics_config import get_panel_config

PANEL_ID = 42

init_engine(os.environ["DATABASE_URL"])

client = QlikEngineClient.from_env()

with get_session() as db:
    cfg = get_panel_config(db, PANEL_ID)

app_id = cfg["app_id"]
objects = cfg["objects"]
scenarios = cfg.get("scenarios", [])

client.open_doc(app_id)

# ✅ 1) baseline (sem filtro)
client.clear_all()
baseline = {}
for o in objects:
    baseline[o["name"]] = client.get_kpi_value(o["id"])
print("\n=== BASELINE (SEM FILTRO) ===")
pprint(baseline)

# ✅ 2) cenários (com filtro)
for sc in scenarios:
    client.apply_selections(sc.get("selections", []), clear_first=True)
    snap = {}
    for o in objects:
        snap[o["name"]] = client.get_kpi_value(o["id"])
    print(f"\n=== CENÁRIO {sc.get('name')} ===")
    pprint(snap)

client.close()
