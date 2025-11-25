print("Script iniciado")

try:
    from qlik.engine_client import QlikEngineClient
    from configs.settings import settings
except Exception as e:
    print("Erro ao importar:", e)
    raise

print("Imports OK!")

print("Testando criação do client...")

client = QlikEngineClient(
    host=settings.qlik_host,
    port=settings.qlik_port,
    xrfkey=settings.qlik_xrfkey,
    user_directory=settings.qlik_user_directory,
    user_id=settings.qlik_user_id,
    client_cert=settings.qlik_client_cert,
    client_key=settings.qlik_client_key,
    root_cert=settings.qlik_root_cert,
    verify_cert=settings.qlik_verify_cert,
)

print("Client criado com sucesso!")
