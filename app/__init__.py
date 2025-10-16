from app.database import init_db
from app.settings import load_settings

if __name__ == "__main__":
    settings = load_settings()
    init_db(settings.database_url)
    print("Banco inicializado com sucesso.")
