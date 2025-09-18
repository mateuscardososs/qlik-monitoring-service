# app/main.py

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

@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)

# =============================================================================
# Helpers
# =============================================================================
def make_qlik_client() -> QlikClient:
    return QlikClient(
        host=settings.QLIK_HOST,
        virtual_proxy=settings.QLIK_VPROXY,
        cert_root=settings.ROOT_CERT_PATH,
        cert_client=settings.CLIENT_CERT_PATH,
        cert_key=settings.CLIENT_KEY_PATH,
        xqlik_user=settings.XQLIK_USER,
    )

# =============================================================================
# Health & Users (sem alterações)
# =============================================================================
@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/users", response_model=schemas.UserOut)
def create_user(payload: schemas.UserCreate, db: Session = Depends(get_db)):
    # ... (código existente)
    try:
        return repo.create_user(db, payload)
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Erro ao gravar usuário: {str(e.orig)}")

@app.get("/users", response_model=list[schemas.UserOut])
def list_users(db: Session = Depends(get_db)):
    return repo.list_users(db)

# =============================================================================
# Qlik: Apps / Sheets / Objects
# =============================================================================
@app.post("/qlik/apps", response_model=schemas.QlikAppOut)
def create_app(payload: schemas.QlikAppCreate, db: Session = Depends(get_db)):
    # NOTA: Esta rota apenas REGISTRA um app que JÁ EXISTE no Qlik.
    return repo.create_app(db, payload)

@app.get("/qlik/apps", response_model=list[schemas.QlikAppOut])
def list_apps(db: Session = Depends(get_db)):
    return repo.list_apps(db)


@app.post("/qlik/sheets", response_model=schemas.QlikSheetOut)
def create_sheet(payload: schemas.QlikSheetCreate, db: Session = Depends(get_db)):
    app_db = repo.get_app(db, payload.app_db_id)
    if not app_db:
        raise HTTPException(status_code=404, detail=f"App com id (banco) {payload.app_db_id} não encontrado.")

    client = make_qlik_client()
    try:
        qlik_sheet_info = client.create_sheet_in_app(
            app_id=app_db.app_id, 
            sheet_title=payload.title
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Erro ao criar sheet no Qlik: {e}")

    new_sheet_qlik_id = qlik_sheet_info.get("qInfo", {}).get("qId")
    if not new_sheet_qlik_id:
        raise HTTPException(status_code=500, detail="Qlik não retornou um ID para a nova sheet.")
    
    # Assume que o schema `QlikSheetCreate` tem um campo `sheet_id` para o ID do Qlik
    payload_to_db = payload.model_dump()
    payload_to_db["sheet_id"] = new_sheet_qlik_id
    
    # Assumindo que você terá um schema específico ou ajustará o repo.
    # Se repo.create_sheet espera um objeto Pydantic, é bom criar um schema para isso.
    # Ex: repo.create_sheet(db, schemas.QlikSheetCreateInternal(**payload_to_db))
    return repo.create_sheet(db, payload_to_db)


@app.get("/qlik/sheets", response_model=list[schemas.QlikSheetOut])
def list_sheets(db: Session = Depends(get_db)):
    return repo.list_sheets(db)


@app.post("/qlik/objects", response_model=schemas.QlikObjectOut)
def create_object(payload: schemas.QlikObjectCreate, db: Session = Depends(get_db)):
    join = repo.get_sheet_joined(db, payload.sheet_db_id)
    if not join:
        raise HTTPException(status_code=404, detail=f"Sheet com id (banco) {payload.sheet_db_id} não encontrada.")
    sheet_db, app_db = join
    
    # Definição de um KPI genérico. Adapte conforme a necessidade.
    object_properties = {
        "qInfo": {"qType": "kpi"},
        "qMetaDef": {"title": payload.title},
        "qHyperCubeDef": {
            "qMeasures": [{"qDef": {"qDef": payload.object_id}}]
        }
    }
    client = make_qlik_client()
    try:
        qlik_object_info = client.create_generic_object(
            app_id=app_db.app_id, 
            object_properties=object_properties
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Erro ao criar objeto no Qlik: {e}")

    new_object_qlik_id = qlik_object_info.get("qInfo", {}).get("qId")
    if not new_object_qlik_id:
        raise HTTPException(status_code=500, detail="Qlik não retornou um ID para o novo objeto.")
        
    payload_to_db = payload.model_dump()
    payload_to_db["object_id"] = new_object_qlik_id

    return repo.create_object(db, payload_to_db)


@app.get("/qlik/objects", response_model=list[schemas.QlikObjectOut])
def list_objects(db: Session = Depends(get_db)):
    return repo.list_objects(db)


# =============================================================================
# Subscriptions & Leitura de KPI (sem alterações)
# =============================================================================
@app.post("/subscriptions", response_model=schemas.SubscriptionOut)
def create_subscription(payload: schemas.SubscriptionCreate, db: Session = Depends(get_db)):
    # ... (código existente)
    try:
        return repo.create_subscription(db, payload)
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Erro ao gravar assinatura: {str(e.orig)}")

@app.get("/subscriptions", response_model=list[schemas.SubscriptionOut])
def list_subscriptions(db: Session = Depends(get_db)):
    return repo.list_subscriptions(db)

@app.get("/debug/qlik/{app_id}", response_model=schemas.KPIValue)
def debug_kpi(
    app_id: str,
    object_id: str = Query(..., description="ID do objeto/KPI no Qlik"),
):
    # ... (código existente)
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
    # ... (código existente)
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