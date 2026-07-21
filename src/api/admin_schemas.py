from __future__ import annotations

from datetime import datetime
import re
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


CHANNELS = {"whatsapp", "email", "both"}
FREQUENCIES = {"daily", "weekly", "monthly", "on_change_only", "interval"}
PERMISSION_LEVELS = {"admin", "nivel1", "nivel2", "nivel3"}
SUMMARY_MODES = {"full", "short"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9]{10,15}$")


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _validate_contact_payload(phone: Optional[str], email: Optional[str], channel: Optional[str]) -> None:
    phone = _clean(phone)
    email = _clean(email)
    channel = channel or "both"
    if channel not in CHANNELS:
        raise ValueError("Canal deve ser WhatsApp, e-mail ou ambos.")
    if phone and not PHONE_RE.match(phone):
        raise ValueError("Telefone deve estar em formato E.164 simples, por exemplo +5581999990012.")
    if email and not EMAIL_RE.match(email):
        raise ValueError("E-mail inválido.")
    if not phone and not email:
        raise ValueError("Informe telefone ou e-mail.")
    if channel == "whatsapp" and not phone:
        raise ValueError("Canal WhatsApp exige telefone.")
    if channel == "email" and not email:
        raise ValueError("Canal e-mail exige e-mail.")
    if channel == "both" and (not phone or not email):
        raise ValueError("Canal ambos exige telefone e e-mail.")


class LoginRequest(BaseModel):
    username: str
    password: str


class PanelIn(BaseModel):
    name: str
    description: Optional[str] = None
    file_name: str
    qlik_app_id: Optional[str] = None
    min_permission_level: Optional[str] = None
    schedule_cron: Optional[str] = None
    filter_config: Optional[dict[str, Any]] = None
    is_active: bool = True
    notifications_paused: bool = True

    @field_validator("name", "file_name")
    @classmethod
    def _required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Campo obrigatório.")
        return value


class PanelPatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    file_name: Optional[str] = None
    qlik_app_id: Optional[str] = None
    min_permission_level: Optional[str] = None
    schedule_cron: Optional[str] = None
    filter_config: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None
    notifications_paused: Optional[bool] = None


class PanelObjectIn(BaseModel):
    object_id: str
    object_type: Optional[str] = None
    name: Optional[str] = None
    position: Optional[int] = None
    is_active: bool = True


class PanelObjectPatch(BaseModel):
    object_type: Optional[str] = None
    name: Optional[str] = None
    position: Optional[int] = None
    is_active: Optional[bool] = None


class ContactIn(BaseModel):
    name: Optional[str] = None
    phone_e164: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    preferred_channel: str = "both"
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_contact(self) -> "ContactIn":
        self.phone_e164 = _clean(self.phone_e164)
        self.email = _clean(self.email)
        self.preferred_channel = (self.preferred_channel or "both").strip().lower()
        _validate_contact_payload(self.phone_e164, self.email, self.preferred_channel)
        return self


class ContactPatch(BaseModel):
    name: Optional[str] = None
    phone_e164: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    preferred_channel: Optional[str] = None
    is_active: Optional[bool] = None

    @model_validator(mode="after")
    def _validate_partial_contact(self) -> "ContactPatch":
        if self.preferred_channel is not None:
            self.preferred_channel = self.preferred_channel.strip().lower()
            if self.preferred_channel not in CHANNELS:
                raise ValueError("Canal deve ser WhatsApp, e-mail ou ambos.")
        if self.email is not None:
            self.email = _clean(self.email)
            if self.email and not EMAIL_RE.match(self.email):
                raise ValueError("E-mail inválido.")
        if self.phone_e164 is not None:
            self.phone_e164 = _clean(self.phone_e164)
            if self.phone_e164 and not PHONE_RE.match(self.phone_e164):
                raise ValueError("Telefone deve estar em formato E.164 simples, por exemplo +5581999990012.")
        return self


class PermissionIn(BaseModel):
    contact_id: int
    permission_level: str = Field(default="nivel3")
    summary_mode: str = "full"
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_permission(self) -> "PermissionIn":
        if self.permission_level not in PERMISSION_LEVELS:
            raise ValueError("Nível de permissão inválido.")
        if self.summary_mode not in SUMMARY_MODES:
            raise ValueError("Modo de resumo inválido.")
        return self


class PermissionPatch(BaseModel):
    permission_level: Optional[str] = None
    summary_mode: Optional[str] = None
    is_active: Optional[bool] = None


class NotificationRuleIn(BaseModel):
    panel_id: int
    frequency: str = "daily"
    interval_seconds: Optional[int] = None
    object_id: Optional[str] = None
    channel: str = "both"
    cron_expression: Optional[str] = None
    send_if_no_change: bool = False
    is_active: bool = True
    notifications_paused: bool = True

    @field_validator("object_id", "cron_expression", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Optional[str]) -> Optional[str]:
        return _clean(value)

    @model_validator(mode="after")
    def _validate_rule(self) -> "NotificationRuleIn":
        self.frequency = (self.frequency or "").strip().lower()
        self.channel = (self.channel or "both").strip().lower()
        if self.frequency not in FREQUENCIES:
            raise ValueError("Frequência inválida.")
        if self.channel not in CHANNELS:
            raise ValueError("Canal inválido.")
        if self.cron_expression:
            raise ValueError("Cron por regra ainda não está habilitado. Use frequência ou intervalo.")
        if self.frequency == "interval" and (self.interval_seconds is None or self.interval_seconds <= 0):
            raise ValueError("Intervalo em segundos deve ser positivo.")
        if self.frequency != "interval" and self.interval_seconds is not None and self.interval_seconds <= 0:
            raise ValueError("Intervalo em segundos deve ser positivo.")
        return self


class NotificationRulePatch(BaseModel):
    frequency: Optional[str] = None
    interval_seconds: Optional[int] = None
    object_id: Optional[str] = None
    channel: Optional[str] = None
    cron_expression: Optional[str] = None
    send_if_no_change: Optional[bool] = None
    is_active: Optional[bool] = None
    notifications_paused: Optional[bool] = None

    @field_validator("object_id", "cron_expression", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Optional[str]) -> Optional[str]:
        return _clean(value)

    @model_validator(mode="after")
    def _validate_rule_patch(self) -> "NotificationRulePatch":
        if self.frequency is not None:
            self.frequency = self.frequency.strip().lower()
            if self.frequency not in FREQUENCIES:
                raise ValueError("Frequência inválida.")
        if self.channel is not None:
            self.channel = self.channel.strip().lower()
            if self.channel not in CHANNELS:
                raise ValueError("Canal inválido.")
        if self.cron_expression:
            raise ValueError("Cron por regra ainda não está habilitado. Use frequência ou intervalo.")
        if self.interval_seconds is not None and self.interval_seconds <= 0:
            raise ValueError("Intervalo em segundos deve ser positivo.")
        return self


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    panel_id: Optional[int]
    contact_id: Optional[int]
    channel: str
    status: str
    summary: Optional[str]
    error: Optional[str]
    attempts: int
    created_at: datetime


class ConfirmedSendRequest(BaseModel):
    confirmed: bool = False
    contact_id: Optional[int] = None
    force: bool = False

    @model_validator(mode="after")
    def _require_confirmation(self) -> "ConfirmedSendRequest":
        if not self.confirmed:
            raise ValueError("Confirme explicitamente o envio antes de continuar.")
        return self


class NotificationControlPatch(BaseModel):
    notifications_paused: bool
