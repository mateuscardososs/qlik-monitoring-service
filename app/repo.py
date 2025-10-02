from __future__ import annotations

from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import (
    Panel,
    PanelHash,
    PanelSnapshot,
    Phone,
    PhonePanelPermission,
    get_session,
)
from .settings import PermissionLevel


class Repo:
    """Repository wrapper exposing higher level persistence helpers."""

    def __init__(self, session: Session | None = None) -> None:
        self.session = session or get_session()
        self._owns_session = session is None

    def __enter__(self) -> "Repo":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - context manager plumbing
        self.close()

    # Panels -----------------------------------------------------------------
    def get_or_create_panel(self, file_name: str, panel_name: str) -> Panel:
        stmt = select(Panel).where(Panel.file_name == file_name)
        panel = self.session.scalars(stmt).first()
        if panel:
            if panel.name != panel_name:
                panel.name = panel_name
            return panel
        panel = Panel(file_name=file_name, name=panel_name)
        self.session.add(panel)
        self.session.flush()
        return panel

    # Hashes -----------------------------------------------------------------
    def get_panel_hash(self, panel_id: int) -> str | None:
        stmt = select(PanelHash.sha256).where(PanelHash.panel_id == panel_id)
        return self.session.scalars(stmt).first()

    def upsert_panel_hash(self, panel_id: int, sha256: str) -> None:
        stmt = select(PanelHash).where(PanelHash.panel_id == panel_id)
        record = self.session.scalars(stmt).first()
        if record:
            record.sha256 = sha256
            return
        self.session.add(PanelHash(panel_id=panel_id, sha256=sha256))

    # Snapshots ---------------------------------------------------------------
    def get_panel_snapshot(self, panel_id: int) -> Dict | None:
        stmt = select(PanelSnapshot.data).where(PanelSnapshot.panel_id == panel_id)
        return self.session.scalars(stmt).first()

    def upsert_panel_snapshot(self, panel_id: int, data: Dict) -> None:
        stmt = select(PanelSnapshot).where(PanelSnapshot.panel_id == panel_id)
        record = self.session.scalars(stmt).first()
        if record:
            record.data = data
            return
        self.session.add(PanelSnapshot(panel_id=panel_id, data=data))

    # Phones & permissions ----------------------------------------------------
    def get_or_create_phone(self, phone_e164: str) -> Phone:
        stmt = select(Phone).where(Phone.phone_e164 == phone_e164)
        phone = self.session.scalars(stmt).first()
        if phone:
            return phone
        phone = Phone(phone_e164=phone_e164)
        self.session.add(phone)
        self.session.flush()
        return phone

    def set_phone_permission(self, phone: Phone, panel: Panel, level: PermissionLevel) -> None:
        stmt = select(PhonePanelPermission).where(
            PhonePanelPermission.phone_id == phone.id,
            PhonePanelPermission.panel_id == panel.id,
        )
        permission = self.session.scalars(stmt).first()
        if permission:
            permission.permission_level = level.value
            return
        self.session.add(
            PhonePanelPermission(
                phone_id=phone.id,
                panel_id=panel.id,
                permission_level=level.value,
            )
        )

    def get_authorized_phones(self, panel_id: int, min_level: PermissionLevel) -> List[Dict[str, str]]:
        stmt = (
            select(Phone.phone_e164, PhonePanelPermission.permission_level)
            .join(PhonePanelPermission, Phone.id == PhonePanelPermission.phone_id)
            .where(PhonePanelPermission.panel_id == panel_id)
        )
        authorized: List[Dict[str, str]] = []
        for phone_e164, level_value in self.session.execute(stmt):
            level = PermissionLevel.from_string(level_value, default=PermissionLevel.NIVEL3)
            if level.allows(min_level):
                authorized.append({
                    "phone_e164": phone_e164,
                    "permission_level": level.value,
                })
        authorized.sort(
            key=lambda item: PermissionLevel.from_string(item["permission_level"]).weight,
            reverse=True,
        )
        return authorized

    def close(self) -> None:
        if self._owns_session:
            self.session.close()
