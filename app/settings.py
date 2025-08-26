from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict
import os

class Settings(BaseSettings):
    QLIK_HOST: str
    QLIK_VIRTUAL_PROXY: str | None = None
    QLIK_APP_ID: str
    QLIK_OBJECT_ID: str
    QLIK_CERT_ROOT: str
    QLIK_CERT_CLIENT: str
    QLIK_CERT_KEY: str
    QLIK_XQLIK_USER: str  # ex.: "UserDirectory=internal; UserId=sa_engine"

    WHATSAPP_TOKEN: str
    WHATSAPP_PHONE_NUMBER_ID: str

    ADMIN_PHONES: str
    MANAGER_PHONES: str | None = ""
    SUBSCRIBER_PHONES: str | None = ""

    DATABASE_URL: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def allowlist(self) -> dict[str, set[str]]:
        def to_set(s: str | None): 
            return set([x.strip() for x in (s or "").split(",") if x.strip()])
        return {
            "ADMIN": to_set(self.ADMIN_PHONES),
            "MANAGER": to_set(self.MANAGER_PHONES),
            "SUBSCRIBER": to_set(self.SUBSCRIBER_PHONES),
        }

settings = Settings()
