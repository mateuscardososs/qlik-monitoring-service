from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from time import time
from typing import Dict, Tuple
import zipfile

from configs.settings import load_settings

DEFAULT_SALES = 12_500.0
DEFAULT_ESTOQUE = 40


def _read_existing_metrics(path: Path) -> Tuple[float, int]:
    if not path.exists():
        return DEFAULT_SALES, DEFAULT_ESTOQUE
    try:
        with zipfile.ZipFile(path) as archive:
            with archive.open("metrics.json") as handle:
                payload = json.load(handle)
                sales = float(payload.get("metrics", {}).get("sales", {}).get("total", DEFAULT_SALES))
                estoque = int(payload.get("metrics", {}).get("estoque", {}).get("itens", DEFAULT_ESTOQUE))
                return sales, estoque
    except (KeyError, json.JSONDecodeError, zipfile.BadZipFile, ValueError):
        return DEFAULT_SALES, DEFAULT_ESTOQUE


def _build_payload(sales: float, estoque: int) -> Dict[str, object]:
    ticket = sales / max(estoque, 1)
    return {
        "metrics": {
            "sales": {"total": round(sales, 2), "currency": "BRL", "updated_at": time()},
            "estoque": {"itens": estoque, "updated_at": time()},
        },
        "kpis": {
            "ticket_medio": round(ticket, 2),
        },
        "vendas": {
            "ultima_atualizacao": time(),
        },
    }


def _write_qvf(path: Path, payload: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "generated_at": time(),
        "file": path.name,
        "records": {
            "sales_total": payload["metrics"]["sales"]["total"],
            "estoque_itens": payload["metrics"]["estoque"]["itens"],
        },
    }
    load_script = "// Script de carga de teste\nLOAD * INLINE [sales, estoque];"
    load_model = {
        "tables": [
            {"name": "FATURAMENTO", "rows": int(payload["metrics"]["estoque"]["itens"])},
            {"name": "DIM_CLIENTE", "rows": 1200},
        ]
    }
    document_metadata = f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<qvf>
  <generated_at>{metadata['generated_at']}</generated_at>
  <file>{metadata['file']}</file>
</qvf>
"""

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metrics.json", json.dumps(payload, indent=2))
        archive.writestr("about.json", json.dumps(metadata, indent=2))
        archive.writestr("LoadScript.txt", load_script)
        archive.writestr("LoadModel.json", json.dumps(load_model, indent=2))
        archive.writestr("DocumentMetadata.xml", document_metadata)


def build_parser(default_dir: Path) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create or update a demo QVF archive.")
    parser.add_argument("--dir", default=str(default_dir), help="Directory where the QVF will be stored")
    parser.add_argument("--name", default="Demo.qvf", help="File name for the QVF")
    parser.add_argument("--sales", type=float, help="Sales total to persist in metrics.json")
    parser.add_argument("--estoque", type=int, help="Inventory quantity to persist")
    parser.add_argument("--update", action="store_true", help="Update an existing file applying a small variation")
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    load_settings.cache_clear()
    settings = load_settings()
    parser = build_parser(settings.qvf_dir_path)
    args = parser.parse_args()

    target_dir = Path(args.dir)
    qvf_path = target_dir / args.name

    base_sales, base_estoque = _read_existing_metrics(qvf_path)
    sales = args.sales if args.sales is not None else base_sales
    estoque = args.estoque if args.estoque is not None else base_estoque

    if args.update and qvf_path.exists():
        sales *= 1.05
        estoque = max(0, estoque - 3)

    payload = _build_payload(sales, estoque)
    _write_qvf(qvf_path, payload)
    logging.info("QVF disponivel em %s", qvf_path.resolve())


if __name__ == "__main__":
    main()
