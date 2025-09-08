from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

class Settings(BaseSettings):

    # WhatsApp Cloud API
    WHATSAPP_TOKEN: str = Field(...)
    WHATSAPP_PHONE_NUMBER_ID: str = Field(...)

    # Qlik
    QLIK_HOST: str = Field(...)
    QLIK_VIRTUAL_PROXY: str | None = None
    QLIK_CERT_ROOT: str = Field(...)
    QLIK_CERT_CLIENT: str = Field(...)
    QLIK_CERT_KEY: str = Field(...)
    QLIK_XQLIK_USER: str | None = None

    # Mantemos opcionais (não usados diretamente)
    QLIK_APP_ID: str | None = None
    QLIK_OBJECT_ID: str | None = None

    # DB
    DATABASE_URL: str = Field(...)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

settings = Settings()
