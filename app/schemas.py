from __future__ import annotations
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field, constr

# ======================
# Enums
# ======================

class UserRole(str, Enum):
    ADMIN = "ADMIN"
    SUBSCRIBER = "SUBSCRIBER"


class Channel(str, Enum):
    WHATSAPP = "WHATSAPP"


# ======================
# Users
# ======================

# E.164: +<código-país><número>, total 8–15 dígitos
E164 = constr(pattern=r"^\+[1-9]\d{7,14}$")

class UserCreate(BaseModel):
    phone_e164: E164 = Field(..., example="+5581999990012")
    name: constr(min_length=1) = Field(..., example="Fulano da Silva")
    role: UserRole = Field(UserRole.SUBSCRIBER, example="SUBSCRIBER")


class UserOut(BaseModel):
    id: int
    phone_e164: str
    name: str
    role: UserRole
    created_at: datetime

    class Config:
        from_attributes = True  # pydantic v2


# ======================
# Qlik App / Sheet / Object
# ======================

class QlikAppCreate(BaseModel):
    name: constr(min_length=1)
    app_id: constr(min_length=1)


class QlikAppOut(BaseModel):
    id: int
    name: str
    app_id: str
    created_at: datetime

    class Config:
        from_attributes = True


class QlikSheetCreate(BaseModel):
    app_db_id: int
    sheet_id: constr(min_length=1)
    title: constr(min_length=1)


class QlikSheetOut(BaseModel):
    id: int
    app_id_fk: int
    sheet_id: str
    title: str
    created_at: datetime

    class Config:
        from_attributes = True


class QlikObjectCreate(BaseModel):
    sheet_db_id: int
    object_id: constr(min_length=1)
    title: constr(min_length=1)


class QlikObjectOut(BaseModel):
    id: int
    sheet_id_fk: int
    object_id: str
    title: str
    created_at: datetime

    class Config:
        from_attributes = True


# ======================
# Subscriptions
# ======================

class SubscriptionCreate(BaseModel):
    user_id_fk: int
    object_id_fk: int
    channel: Channel = Field(Channel.WHATSAPP)
    active: bool = True


class SubscriptionOut(BaseModel):
    id: int
    user_id_fk: int
    object_id_fk: int
    channel: Channel
    active: bool
    created_at: datetime

    class Config:
        from_attributes = True


# ======================
# Leitura de KPI
# ======================

class QlikReadRequest(BaseModel):
    app_id: str | None = None
    object_id: str | None = None
    object_db_id: int | None = None


class KPIValue(BaseModel):
    name: str
    value: float | int | str | None = None
    text: str | None = None
