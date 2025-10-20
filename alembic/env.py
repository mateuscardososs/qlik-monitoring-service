from __future__ import annotations

import logging
from logging.config import fileConfig
import os # <-- Adicionado para acessar variáveis de ambiente

from alembic import context
from sqlalchemy import pool, create_engine # Removida a importação de engine_from_config

from app.database import Base
from app.settings import load_settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)
logger = logging.getLogger("alembic.env")

target_metadata = Base.metadata


def get_database_url() -> str:
    settings = load_settings()
    # Garante que a URL seja uma string simples, eliminando quaisquer
    # problemas de tipo ou codificação na fonte.
    return str(settings.database_url) 


def run_migrations_offline() -> None:
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    settings = load_settings() 
    
    # --- BLOCO: LIMPEZA DE VARIÁVEIS DE AMBIENTE PostgreSQL ---
    # Remove variáveis que poderiam forçar o uso do driver psycopg2.
    for key in ['PGDATABASE', 'PGUSER', 'PGPASSWORD', 'DATABASE_URL']:
        if key in os.environ:
            del os.environ[key]
    # --- FIM DA LIMPEZA ---
    
    # Cria o motor de conexão usando a URL limpa do Settings (sqlite:///./app.db)
    connectable = create_engine(
        settings.database_url, # Usando a URL limpa
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
