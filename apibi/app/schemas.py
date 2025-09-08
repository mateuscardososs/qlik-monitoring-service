from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

# ---------- USERS ----------
class UserCreate(BaseModel):
    phone_e164: str
    name: str
    role: str  # ADMIN | MANAGER | SUBSCRIBER

# ---------- DASHBOARDS ----------
class DashboardObjectRef(BaseModel):
    id: str
    sheet_id: Optional[str] = None
    alias: Optional[str] = None
    format: Optional[str] = None  # "money" | "int" | "number" | etc.

class DashboardCreate(BaseModel):
    name: str
    qlik_app_id: str
    objects: List[DashboardObjectRef] = Field(default_factory=list)
    filters: Optional[Dict[str, Any]] = None

# ---------- SUBSCRIPTIONS ----------
class SubscriptionCreate(BaseModel):
    user_id: int
    dashboard_id: int
    schedule: Optional[str] = None
    thresholds: Optional[Dict[str, Any]] = None
