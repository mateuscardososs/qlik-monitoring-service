from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Dict

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.configs.settings import load_settings
from src.utils.database import create_all, get_session, init_engine
from src.utils.repo import Repo


def _parse_object_spec(raw: str) -> Dict[str, object]:
    """Parses a spec string like "id=abc,type=kpi,name=Vendas,position=1"."""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    data: Dict[str, object] = {}
    for part in parts:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key in {"id", "object_id"}:
            data["object_id"] = value
        elif key in {"type", "object_type"}:
            data["object_type"] = value
        elif key == "name":
            data["name"] = value
        elif key == "position":
            try:
                data["position"] = int(value)
            except ValueError:
                raise argparse.ArgumentTypeError(f"position deve ser inteiro: '{value}'") from None
    if "object_id" not in data or "object_type" not in data:
        raise argparse.ArgumentTypeError(
            "Cada --object deve incluir id=<id> e type=<object_type> (opcional: name, position)."
        )
    return data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cria/atualiza objetos (panel_objects) vinculados a um painel.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    panel_group = parser.add_mutually_exclusive_group(required=True)
    panel_group.add_argument("--panel-id", type=int, help="ID do painel ja existente")
    panel_group.add_argument("--panel-file", help="Nome do arquivo do painel (ex: Vendas.qvf)")

    parser.add_argument(
        "--panel-name",
        help="Nome de exibicao do painel (usado apenas se criar via panel_file)",
    )
    parser.add_argument(
        "--object",
        dest="objects",
        action="append",
        required=True,
        help="Especificacao do objeto: id=<id>,type=<tipo>,name=<nome>,position=<n>. Pode repetir a flag.",
    )

    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()

    load_settings.cache_clear()
    settings = load_settings()
    init_engine(settings.database_url)
    create_all()

    session = get_session()
    repo = Repo(session)

    try:
        if args.panel_id:
            panel = repo.get_panel_by_id(args.panel_id)
            if panel is None:
                raise RuntimeError(f"Painel id={args.panel_id} nao encontrado.")
        else:
            panel = repo.get_or_create_panel(
                file_name=args.panel_file,
                panel_name=args.panel_name or Path(args.panel_file).stem,
            )

        specs = [_parse_object_spec(raw) for raw in args.objects]
        for spec in specs:
            repo.upsert_panel_object(
                panel_id=panel.id,
                object_id=spec["object_id"],
                object_type=spec.get("object_type"),
                name=spec.get("name"),
                position=spec.get("position"),
            )
        session.commit()
        logging.info(
            "PanelObjects atualizados", extra={"panel_id": panel.id, "count": len(specs)}
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
