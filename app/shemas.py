from pydantic import BaseModel, Field, constr

class UserCreate(BaseModel):
    phone_e164: constr(strip_whitespace=True)
    name: str | None = None
    role: constr(to_lower=False) = Field(pattern="^(ADMIN|MANAGER|SUBSCRIBER)$")

class DashboardCreate(BaseModel):
    name: str
    qlik_app_id: str
    objects: list[dict] = Field(default_factory=list)
    filters: dict | None = None

class SubscriptionCreate(BaseModel):
    user_id: int
    dashboard_id: int
    schedule: str | None = None
    thresholds: dict | None = None
