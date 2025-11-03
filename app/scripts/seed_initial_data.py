from __future__ import annotations

import logging
from typing import Dict, List, TypedDict

from sqlalchemy.orm import Session
from app.database import Contact, ContactPanelPermission, Panel, get_session, init_engine
from app.settings import load_settings

 # Configuração básica de logging para ver o que o script está fazendo
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class ContactData(TypedDict):
        """Define a estrutura para os dados de um contato."""
        name: str
        email: str
        phone_e164: str


class PanelData(TypedDict):
        """Define a estrutura para os dados de um painel."""
        file_name: str
        name: str


    # --- DADOS A SEREM CADASTRADOS ---

    # Definição do painel a ser cadastrado
PANEL_TO_REGISTER: PanelData = {
        "file_name": "163dfa4f-c4a8-4584-97b5-3510cf787fe2.qvf",  # Adicionei a extensão .qvf
        "name": "Painel de Metas",
    }

    # Lista de contatos a serem cadastrados
CONTACTS_TO_REGISTER: List[ContactData] = [
        {
            "name": "Mateus Cardoso",
            "email": "pessoa1@example.com",
            "phone_e164": "+5581999990010",
        },
        {
            "name": "David Montavão",
            "email": "pessoa0@example.com",
            "phone_e164": "+5581999990013", # Número corrigido
        },
        {
            "name": "Nikoly da Conceição Silva",
            "email": "pessoa4@example.com",
            "phone_e164": "+5581999990009",
        },
    ]


def get_or_create(session: Session, model, defaults: Dict | None = None, **kwargs) -> any:
        """
        Busca um objeto pelo kwargs. Se não encontrar, cria um novo com os defaults.
        """
        instance = session.query(model).filter_by(**kwargs).one_or_none()
        if instance:
            logging.info(f"Encontrado registro existente para {model.__name__}: {kwargs}")
            return instance
        else:
            kwargs.update(defaults or {})
            instance = model(**kwargs)
            session.add(instance)
            session.flush()  # Garante que o ID seja gerado para uso imediato
            logging.info(f"Criado novo registro para {model.__name__}: {kwargs}")
            return instance


def main():
        """
        Função principal que executa o cadastro (seeding) no banco de dados.
        """
        load_settings.cache_clear()
        settings = load_settings()
        init_engine(settings.database_url)
        session = get_session()

        try:
            # 1. Cadastra o Painel
            logging.info("--- Cadastrando o Painel ---")
            panel = get_or_create(session, Panel, file_name=PANEL_TO_REGISTER["file_name"], defaults={"name": PANEL_TO_REGISTER["name"]})

            # 2. Cadastra os Contatos e as Permissões
            logging.info("\n--- Cadastrando Contatos e Permissões ---")
            for contact_data in CONTACTS_TO_REGISTER:
                # Prioriza buscar/criar pelo email, pois é mais provável ser único
                contact = get_or_create(
                    session,
                    Contact,
                    email=contact_data["email"],
                    defaults={"phone_e164": contact_data["phone_e164"]},
                )

                # Dá a permissão de 'admin' para o contato neste painel
                permission = get_or_create(
                    session,
                    ContactPanelPermission,
                    contact_id=contact.id,
                    panel_id=panel.id,
                    defaults={"permission_level": "admin"},
                )
                logging.info(f"Garantida permissão de '{permission.permission_level}' para {contact.email} no painel '{panel.name}'")

            # 3. Salva todas as alterações no banco
            session.commit()
            logging.info("\n--- Todos os dados foram salvos com sucesso! ---")

        except Exception as e:
            logging.error(f"Ocorreu um erro: {e}", exc_info=True) # Adiciona traceback ao log
            session.rollback()
        finally:
            session.close()


if __name__ == "__main__":
        main()