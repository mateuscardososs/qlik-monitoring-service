from dotenv import load_dotenv
load_dotenv()

from pprint import pprint

from qlik.engine_client import QlikEngineClient
from qlik.semantic_snapshot import capture_semantic_snapshot

PANEL_ID = 42  # Processos migrados PJe 1.x

client = QlikEngineClient.from_env()

result = capture_semantic_snapshot(
    panel_id=PANEL_ID,
    engine_client=client,
)

pprint(result)
