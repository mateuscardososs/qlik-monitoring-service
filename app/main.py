from __future__ import annotations

import os
from fastapi import FastAPI, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from .database import Base, engine, get_db
from . import models, schemas, repo
from .qlik_client import QlikClient
from .settings import settings


app = FastAPI(title="API BI → Qlik → WhatsApp (core)")


# =============================================================================
# Startup
# =============================================================================
@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)


# =============================================================================
# Helpers
# =============================================================================
def _path_in_cert_dir(name: str) -> str:
    """Monta o caminho do arquivo de certificado dentro de QLIK_CERTS_DIR,
    exceto se já vier absoluto."""
    if not name:
        return ""
    return name if os.path.isabs(name) else os.path.join(settings.QLIK_CERTS_DIR, name)


def make_qlik_client() -> QlikClient:
    """Instancia o cliente Qlik a partir do .env (settings)."""
    return QlikClient(
        host=settings.QLIK_HOST,
        virtual_proxy=settings.QLIK_VPROXY,
        cert_root=_path_in_cert_dir(settings.QLIK_ROOT_CERT),
        cert_client=_path_in_cert_dir(settings.QLIK_CLIENT_CERT),
        cert_key=_path_in_cert_dir(settings.QLIK_CLIENT_KEY),
        xqlik_user=settings.XQLIK_USER,
        force_mock=settings.QLIK_MOCK,
    )


# =============================================================================
# Health
# =============================================================================
@app.get("/health")
def health():
    return {"status": "ok"}


# =============================================================================
# Users
# =============================================================================
@app.post("/users", response_model=schemas.UserOut)
def create_user(payload: schemas.UserCreate, db: Session = Depends(get_db)):
    try:
        return repo.create_user(db, payload)
    except IntegrityError as e:
        db.rollback()
        # NOT NULL/UNIQUE etc → 400 mais amigável
        raise HTTPException(status_code=400, detail=f"Erro ao gravar usuário: {str(e.orig)}")


@app.get("/users", response_model=list[schemas.UserOut])
def list_users(db: Session = Depends(get_db)):
    return repo.list_users(db)


# =============================================================================
# Qlik: Apps / Sheets / Objects
# =============================================================================
@app.post("/qlik/apps", response_model=schemas.QlikAppOut)
def create_app(payload: schemas.QlikAppCreate, db: Session = Depends(get_db)):
    return repo.create_app(db, payload)


@app.get("/qlik/apps", response_model=list[schemas.QlikAppOut])
def list_apps(db: Session = Depends(get_db)):
    return repo.list_apps(db)


@app.post("/qlik/sheets", response_model=schemas.QlikSheetOut)
def create_sheet(payload: schemas.QlikSheetCreate, db: Session = Depends(get_db)):
    return repo.create_sheet(db, payload)


@app.get("/qlik/sheets", response_model=list[schemas.QlikSheetOut])
def list_sheets(db: Session = Depends(get_db)):
    return repo.list_sheets(db)


@app.post("/qlik/objects", response_model=schemas.QlikObjectOut)
def create_object(payload: schemas.QlikObjectCreate, db: Session = Depends(get_db)):
    return repo.create_object(db, payload)


@app.get("/qlik/objects", response_model=list[schemas.QlikObjectOut])
def list_objects(db: Session = Depends(get_db)):
    return repo.list_objects(db)


# =============================================================================
# Subscriptions
# =============================================================================
@app.post("/subscriptions", response_model=schemas.SubscriptionOut)
def create_subscription(payload: schemas.SubscriptionCreate, db: Session = Depends(get_db)):
    try:
        return repo.create_subscription(db, payload)
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Erro ao gravar assinatura: {str(e.orig)}")


@app.get("/subscriptions", response_model=list[schemas.SubscriptionOut])
def list_subscriptions(db: Session = Depends(get_db)):
    return repo.list_subscriptions(db)


# =============================================================================
# Leitura de KPI (Qlik)
# =============================================================================
@app.get("/debug/qlik/{app_id}", response_model=schemas.KPIValue)
def debug_kpi(
    app_id: str,
    object_id: str = Query(..., description="ID do objeto/KPI no Qlik"),
):
    client = make_qlik_client()
    try:
        out = client.get_kpi_value(app_id=app_id, object_id=object_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Erro ao consultar Qlik: {e}")

    return schemas.KPIValue(
        name=out.get("name") or object_id,
        value=out.get("value"),
        text=out.get("text"),
    )


@app.post("/qlik/read", response_model=schemas.KPIValue)
def read_kpi(body: schemas.QlikReadRequest, db: Session = Depends(get_db)):
    """
    Opção A (direta): informar app_id + object_id
    Opção B (por banco): informar object_db_id (id em qlik_objects)
    """
    app_id = body.app_id
    object_id = body.object_id

    if body.object_db_id and not (app_id and object_id):
        join = repo.get_object_joined(db, body.object_db_id)
        if not join:
            raise HTTPException(status_code=404, detail="Objeto não encontrado no banco.")
        obj, sheet, app = join
        if not (obj and sheet and app):
            raise HTTPException(status_code=400, detail="Relação app/sheet/object inconsistente.")
        app_id = app.app_id
        object_id = obj.object_id

    if not (app_id and object_id):
        raise HTTPException(status_code=422, detail="Informe (app_id e object_id) ou (object_db_id).")

    client = make_qlik_client()
    try:
        out = client.get_kpi_value(app_id=app_id, object_id=object_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Erro ao consultar Qlik: {e}")

    return schemas.KPIValue(
        name=out.get("name") or object_id,
        value=out.get("value"),
        text=out.get("text"),
    )
