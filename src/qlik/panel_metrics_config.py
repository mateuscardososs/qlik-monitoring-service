from __future__ import annotations

from typing import Dict, List, Optional, Any
from sqlalchemy.orm import Session

from utils.database import Panel, PanelObject


def get_panel_config(db: Session, panel_id: int) -> Dict[str, Any]:
    panel: Optional[Panel] = (
        db.query(Panel)
        .filter(Panel.id == panel_id)
        .one_or_none()
    )

    if panel is None:
        raise ValueError(f"Panel {panel_id} not found")

    objects: List[PanelObject] = (
        db.query(PanelObject)
        .filter(PanelObject.panel_id == panel_id)
        .filter(PanelObject.is_active.is_(True))
        .order_by(PanelObject.position)
        .all()
    )

    filter_config = panel.filter_config or {}
    selections = filter_config.get("selections", [])
    scenarios = filter_config.get("scenarios", [])

    return {
        "app_id": panel.qlik_app_id,
        "objects": [
            {
                "id": obj.object_id,
                "type": obj.object_type,
                "name": obj.name,
            }
            for obj in objects
        ],
        "selections": selections,
        "scenarios": scenarios,
    }
