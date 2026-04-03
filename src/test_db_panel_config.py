from dotenv import load_dotenv
load_dotenv()

from pprint import pprint
from utils.database import get_session
from qlik.panel_metrics_config import get_panel_config

PANEL_ID = 42

with get_session() as db:
    cfg = get_panel_config(db, PANEL_ID)

pprint(cfg)
