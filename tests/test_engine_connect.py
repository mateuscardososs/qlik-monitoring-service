from dotenv import load_dotenv
load_dotenv()  # carrega o .env da raiz do projeto

from qlik.engine_client import QlikEngineClient

APP_ID = "163dfa4f-c4a8-4584-97b5-3510cf787fe2"

client = QlikEngineClient.from_env()

print("HOST:", client.settings.host)
print("PORT:", client.settings.port)
print("SECURE:", client.settings.secure)

client.open_doc(APP_ID)
layout = client.get_layout()
print("OK! App title:", layout.get("qTitle") or layout.get("title"))
client.close()
