from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from configs.settings import PermissionLevel
from utils.database import (
    Contact,
    ContactPanelPermission,
    Panel,
    PanelHash,
    PanelNotificationRule,
    PanelObject,
    PanelSemanticSnapshot,
    PanelSnapshot,
)

logger = logging.getLogger(__name__)

# evita ALTER TABLE repetidos no ciclo do watcher
_SEND_IF_NO_CHANGE_COLUMN_CHECKED = False


class Repo:
    """Encapsula as operações CRUD para a base de dados."""

    def __init__(self, session: Optional[Session] = None) -> None:
        """Inicializa o repositório com uma sessão de base de dados."""
        from utils.database import get_session

        self.session = session or get_session()

    # ---------------------------------------------------------------------
    # PAINÉIS
    # ---------------------------------------------------------------------

    def get_or_create_panel(self, file_name: str, panel_name: str) -> Panel:
        """Obtém ou cria um registo de Painel com base no seu nome de ficheiro."""
        stmt = select(Panel).where(Panel.file_name == file_name)
        panel = self.session.execute(stmt).scalar_one_or_none()
        if not panel:
            panel = Panel(name=panel_name, file_name=file_name)
            self.session.add(panel)
            self.session.flush()  # Garante que o ID seja gerado para uso imediato
            logger.info(
                "Novo painel criado na base de dados",
                extra={"file_name": file_name, "panel_id": panel.id},
            )
        return panel

    def get_panel_by_file_name(self, file_name: str) -> Optional[Panel]:
        """Retorna um painel pelo nome de ficheiro, se existir."""
        stmt = select(Panel).where(Panel.file_name == file_name)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_panels_with_app_id(self) -> List[Panel]:
        """Retorna todos os painéis que possuem qlik_app_id cadastrado."""
        stmt = select(Panel).where(Panel.qlik_app_id.isnot(None))
        return list(self.session.execute(stmt).scalars().all())

    def get_panel_by_id(self, panel_id: int) -> Optional[Panel]:
        """Retorna um painel pelo seu ID."""
        stmt = select(Panel).where(Panel.id == panel_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def upsert_panel_object(
        self,
        panel_id: int,
        object_id: str,
        object_type: Optional[str],
        name: Optional[str] = None,
        position: Optional[int] = None,
    ) -> PanelObject:
        """Cria ou atualiza um registro de panel_object para o painel."""
        stmt = select(PanelObject).where(
            PanelObject.panel_id == panel_id,
            PanelObject.object_id == object_id,
        )
        record = self.session.execute(stmt).scalar_one_or_none()
        if record:
            record.object_type = object_type
            record.name = name
            record.position = position
        else:
            record = PanelObject(
                panel_id=panel_id,
                object_id=object_id,
                object_type=object_type,
                name=name,
                position=position,
            )
            self.session.add(record)
        self.session.flush()
        return record

    # ---------------------------------------------------------------------
    # HASH / SNAPSHOT
    # ---------------------------------------------------------------------

    def upsert_panel_hash(self, panel_id: int, sha256: str) -> None:
        """Atualiza ou insere um registo de hash para um painel."""
        stmt = select(PanelHash).where(PanelHash.panel_id == panel_id)
        record = self.session.execute(stmt).scalar_one_or_none()
        if record:
            record.sha256 = sha256
        else:
            record = PanelHash(panel_id=panel_id, sha256=sha256)
            self.session.add(record)
        self.session.flush()

    def upsert_panel_snapshot(self, panel_id: int, data: Dict[str, Any]) -> None:
        """Atualiza ou insere um registo de snapshot para um painel."""
        stmt = select(PanelSnapshot).where(PanelSnapshot.panel_id == panel_id)
        record = self.session.execute(stmt).scalar_one_or_none()
        if record:
            record.data = data
        else:
            record = PanelSnapshot(panel_id=panel_id, data=data)
            self.session.add(record)
        self.session.flush()

    def get_panel_hash(self, panel_id: int) -> Optional[str]:
        """Retorna o último SHA256 conhecido para um painel, se existir."""
        stmt = select(PanelHash.sha256).where(PanelHash.panel_id == panel_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_panel_snapshot(self, panel_id: int) -> Optional[Dict[str, Any]]:
        """Retorna o último snapshot conhecido para um painel, se existir."""
        stmt = select(PanelSnapshot.data).where(PanelSnapshot.panel_id == panel_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_semantic_snapshot(self, panel_id: int) -> Optional[Dict[str, Any]]:
        """Retorna o último snapshot semântico para um painel, se existir."""
        stmt = select(PanelSemanticSnapshot.data).where(
            PanelSemanticSnapshot.panel_id == panel_id
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def upsert_semantic_snapshot(self, panel_id: int, data: Dict[str, Any]) -> None:
        """Atualiza ou insere snapshot semântico."""
        stmt = select(PanelSemanticSnapshot).where(
            PanelSemanticSnapshot.panel_id == panel_id
        )
        record = self.session.execute(stmt).scalar_one_or_none()
        if record:
            record.data = data
        else:
            record = PanelSemanticSnapshot(panel_id=panel_id, data=data)
            self.session.add(record)
        self.session.flush()

    # ---------------------------------------------------------------------
    # CONTATOS / PERMISSÕES
    # ---------------------------------------------------------------------

    def get_authorized_contacts(
        self,
        panel_id: int,
        min_level: PermissionLevel | str,
    ) -> List[Dict[str, Optional[str]]]:
        """Retorna os contactos autorizados (telefone e/ou e-mail) para um dado painel."""
        if isinstance(min_level, PermissionLevel):
            resolved_min = min_level
        else:
            resolved_min = PermissionLevel.from_string(min_level, default=PermissionLevel.NIVEL3)

        allowed_levels = [
            level.value for level in PermissionLevel if level.allows(resolved_min)
        ]

        stmt = (
            select(
                Contact.id,
                Contact.phone_e164,
                Contact.email,
                Contact.preferred_channel,
                ContactPanelPermission.permission_level,
                ContactPanelPermission.summary_mode,
            )
            .join(
                ContactPanelPermission,
                Contact.id == ContactPanelPermission.contact_id,
            )
            .where(ContactPanelPermission.panel_id == panel_id)
            .where(ContactPanelPermission.permission_level.in_(allowed_levels))
            .where(ContactPanelPermission.is_active.is_(True))
            .where(Contact.is_active.is_(True))
        )
        results = self.session.execute(stmt).all()
        return [
            {
                "contact_id": row.id,
                "phone_e164": row.phone_e164,
                "email": row.email,
                "preferred_channel": row.preferred_channel,
                "permission_level": row.permission_level,
                "summary_mode": row.summary_mode,
            }
            for row in results
        ]

    def get_authorized_phones(
        self,
        panel_id: int,
        min_level: PermissionLevel,
    ) -> List[Dict[str, Optional[str]]]:
        """Alias compatível para testes antigos; delega para get_authorized_contacts."""
        return self.get_authorized_contacts(panel_id, min_level)

    def get_or_create_phone(self, phone_e164: str) -> Contact:
        """Garante a existência de um contacto identificado por telefone."""
        stmt = select(Contact).where(Contact.phone_e164 == phone_e164)
        contact = self.session.execute(stmt).scalar_one_or_none()
        if not contact:
            contact = Contact(phone_e164=phone_e164)
            self.session.add(contact)
            self.session.flush()
        return contact

    def set_phone_permission(
        self,
        contact: Contact,
        panel: Panel,
        level: PermissionLevel,
    ) -> ContactPanelPermission:
        """Associa um contacto a um painel com o nível informado."""
        stmt = select(ContactPanelPermission).where(
            ContactPanelPermission.contact_id == contact.id,
            ContactPanelPermission.panel_id == panel.id,
        )
        permission = self.session.execute(stmt).scalar_one_or_none()
        if permission:
            permission.permission_level = level.value
        else:
            permission = ContactPanelPermission(
                contact_id=contact.id,
                panel_id=panel.id,
                permission_level=level.value,
            )
            self.session.add(permission)
        self.session.flush()
        return permission

    # ---------------------------------------------------------------------
    # REGRAS DE NOTIFICAÇÃO
    # ---------------------------------------------------------------------

    def get_notification_rules(self) -> list[tuple[PanelNotificationRule, Panel]]:
        """Lista as regras de notificação e seus painéis associados."""
        global _SEND_IF_NO_CHANGE_COLUMN_CHECKED

        # Compatibilidade: garante a coluna send_if_no_change em bancos já existentes.
        if not _SEND_IF_NO_CHANGE_COLUMN_CHECKED:
            try:
                dialect = self.session.bind.dialect.name  # type: ignore[union-attr]
            except Exception:
                dialect = ""

            if dialect == "postgresql":
                try:
                    self.session.execute(
                        text(
                            "ALTER TABLE panel_notification_rules "
                            "ADD COLUMN IF NOT EXISTS send_if_no_change BOOLEAN DEFAULT FALSE"
                        )
                    )
                    self.session.commit()
                except Exception:
                    self.session.rollback()
            _SEND_IF_NO_CHANGE_COLUMN_CHECKED = True

        stmt = select(PanelNotificationRule, Panel).join(
            Panel, PanelNotificationRule.panel_id == Panel.id
        ).where(PanelNotificationRule.is_active.is_(True)).where(Panel.is_active.is_(True))
        return list(self.session.execute(stmt).all())

    # ---------------------------------------------------------------------
    # GERÊNCIA DE SESSÃO
    # ---------------------------------------------------------------------

    def close(self) -> None:
        """Fecha a sessão subjacente se esta pertencer a esta instância do repositório."""
        if self.session:
            self.session.close()
