from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from utils.database import Panel, PanelObject


def get_panel_config(db: Session, panel_id: int) -> Dict[str, object]:
    """
    Carrega do banco a configuração de um painel (app_id + objetos).

    Retorna:
    {
        "app_id": "<qlik_app_id>",
        "objects": [
            {"id": "<object_id>", "type": "<object_type>", "name": "<nome>"},
            ...
        ]
    }
    """
    panel: Optional[Panel] = db.query(Panel).filter(Panel.id == panel_id).one_or_none()
    if panel is None:
        raise ValueError(f"Panel {panel_id} not found")

    objects: List[PanelObject] = (
        db.query(PanelObject)
        .filter(PanelObject.panel_id == panel_id)
        .order_by(PanelObject.position)
        .all()
    )

    return {
        "app_id": panel.qlik_app_id,
        "objects": [
            {"id": obj.object_id, "type": obj.object_type, "name": obj.name}
            for obj in objects
        ],
    }
