from dotenv import load_dotenv
load_dotenv()

from pprint import pprint
from qlik.engine_client import QlikEngineClient

APP_ID = "163dfa4f-c4a8-4584-97b5-3510cf787fe2"
KPIS = [
    "11c2289c-c76b-49d5-a7d1-0c576bf2ecbc",
    "fc2162ae-507c-4094-9a38-8796a58209fb",
    "f8f92459-737a-482c-bc43-5bdefb7ee702",
    "f99ede50-98e2-4421-a364-f65a3ad0aae7",
    "2e9e62e0-384b-4448-9670-e113223eb1f0",
]

c = QlikEngineClient.from_env()
c.open_doc(APP_ID)

out = {}
for oid in KPIS:
    out[oid] = c.get_kpi_value(oid)

c.close()
pprint(out)
