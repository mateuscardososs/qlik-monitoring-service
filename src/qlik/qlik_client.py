from __future__ import annotations

import hashlib
import json
import logging
import os
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, List
from zipfile import BadZipFile, ZipFile

from sqlalchemy.orm import Session

from utils.repo import Repo

logger = logging.getLogger(__name__)

METADATA_CANDIDATES = ("LoadModel.json", "LoadScript.txt", "DocumentMetadata.xml")
CHUNK_SIZE = 65_536
SNIPPET_LIMIT = 256_000


# -----------------------------------------------------------------------------
# Dataclass compartilhado (usado tanto para QVF quanto Engine)
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class CheckResult:
    """
    Representa o resultado de processamento de um painel.

    - Para QVF:
        file_name != None, qlik_app_id = None
    - Para Engine:
        file_name = None, qlik_app_id != None
    """

    panel_id: int
    panel_name: str
    file_name: Optional[str]
    sha256: str
    previous_snapshot: Optional[Dict[str, Any]]
    current_snapshot: Dict[str, Any]
    diff: Dict[str, List[Dict[str, Any]]]
    first_run: bool
    skip_notification: bool
    qlik_app_id: Optional[str] = None


# -----------------------------------------------------------------------------
# Utilidades de hashing e leitura
# -----------------------------------------------------------------------------
def calculate_sha256(path: Path) -> str:
    """Retorna o SHA256 de um arquivo no filesystem."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                digest.update(chunk)
    except OSError as exc:
        logger.error(
            "Falha ao ler arquivo para hashing: %s",
            exc,
            extra={"file_path": str(path)},
        )
        raise
    return digest.hexdigest()


def _read_text(handle) -> str:
    data = handle.read(SNIPPET_LIMIT)
    return data.decode("utf-8", errors="ignore")


# -----------------------------------------------------------------------------
# Snapshot de QVF (caminho arquivo)
# -----------------------------------------------------------------------------
def extract_qvf_snapshot(path: Path) -> Dict[str, Any]:
    """
    Gera um snapshot descritivo de um QVF.

    - Se for ZIP: lista manifest interno e extrai snippets de metadados.
    - Se não for ZIP: cria snapshot opaco com metadados do arquivo.
    """
    captured_at = datetime.now(timezone.utc).isoformat()

    # ---- Fallback opaco para QVF não-ZIP ----
    if not zipfile.is_zipfile(path):
        st = os.stat(path)
        pseudo_item = {
            "filename": "__QVF_FILE__",
            "file_size": st.st_size,
            "compressed_size": st.st_size,
            "crc": calculate_sha256(path)[:8],
            "modified_at": datetime.fromtimestamp(
                st.st_mtime, tz=timezone.utc
            ).isoformat(),
        }
        return {
            "manifest": [pseudo_item],
            "metadata_snippets": {},
            "file_count": 1,
            "captured_from": str(path),
            "captured_at": captured_at,
        }

    # ---- Caminho ZIP (QVF tratável como zip) ----
    manifest: List[Dict[str, Any]] = []
    metadata_snippets: Dict[str, str] = {}
    try:
        with ZipFile(path) as archive:
            for info in archive.infolist():
                modified = datetime(*info.date_time, tzinfo=timezone.utc).isoformat()
                manifest.append(
                    {
                        "filename": info.filename,
                        "file_size": info.file_size,
                        "compressed_size": info.compress_size,
                        "crc": f"{info.CRC:08x}",
                        "modified_at": modified,
                    }
                )

            namelist = set(archive.namelist())
            for candidate in METADATA_CANDIDATES:
                if candidate in namelist:
                    with archive.open(candidate) as handle:
                        metadata_snippets[candidate] = _read_text(handle)
    except BadZipFile:
        logger.warning(
            "Arquivo QVF inválido ou corrompido",
            extra={"file_path": str(path)},
        )
        st = os.stat(path)
        pseudo_item = {
            "filename": "__QVF_FILE__",
            "file_size": st.st_size,
            "compressed_size": st.st_size,
            "crc": calculate_sha256(path)[:8],
            "modified_at": datetime.fromtimestamp(
                st.st_mtime, tz=timezone.utc
            ).isoformat(),
        }
        return {
            "manifest": [pseudo_item],
            "metadata_snippets": {},
            "file_count": 1,
            "captured_from": str(path),
            "captured_at": captured_at,
        }
    except OSError as exc:
        logger.error("Erro de I/O ao ler QVF: %s", exc, extra={"file_path": str(path)})
        raise

    return {
        "manifest": manifest,
        "metadata_snippets": metadata_snippets,
        "file_count": len(manifest),
        "captured_from": str(path),
        "captured_at": captured_at,
    }


# -----------------------------------------------------------------------------
# Diff genérico (usado tanto para QVF quanto Engine)
# -----------------------------------------------------------------------------
def compute_diff(
    previous: Optional[Dict[str, Any]],
    current: Dict[str, Any],
    key_field: str = "filename",
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Compara dois snapshots (campo 'manifest') e retorna added/removed/changed.

    - Para QVF (key_field='filename'): mantém a lógica original baseada em CRC
      e file_size.
    - Para Engine (key_field='id'): compara objetos completos.
    """
    prev_manifest = (
        previous.get("manifest", []) if previous and not previous.get("error") else []
    )
    curr_manifest = current.get("manifest", [])

    prev_index = {
        item[key_field]: item for item in prev_manifest if key_field in item
    }
    curr_index = {
        item[key_field]: item for item in curr_manifest if key_field in item
    }

    added = [curr_index[name] for name in curr_index.keys() - prev_index.keys()]
    removed = [prev_index[name] for name in prev_index.keys() - curr_index.keys()]

    changed: List[Dict[str, Any]] = []

    # Lógica específica para QVF (mantém compatibilidade com testes)
    if key_field == "filename":
        for name in curr_index.keys() & prev_index.keys():
            before = prev_index[name]
            after = curr_index[name]
            if (
                before.get("crc") != after.get("crc")
                or before.get("file_size") != after.get("file_size")
            ):
                changed.append({"filename": name, "before": before, "after": after})
    else:
        # Engine (ou outro tipo): se o dicionário mudar, a gente marca como changed
        for key in curr_index.keys() & prev_index.keys():
            before = prev_index[key]
            after = curr_index[key]
            if before != after:
                changed.append({"key": key, "before": before, "after": after})

    return {"added": added, "removed": removed, "changed": changed}


# -----------------------------------------------------------------------------
# Pipeline QVF: check_one_qvf (usado pelos testes originais)
# -----------------------------------------------------------------------------
def check_one_qvf(
    file_path: str,
    session_factory: Callable[[], Session] | None = None,
) -> Optional[CheckResult]:
    """
    Processa um unico ficheiro QVF:
    - Busca ou cria painel pelo file_name.
    - Persiste hash e snapshot; retorna CheckResult quando houver alteracao.
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(file_path)

    session = session_factory() if session_factory else None
    repo = Repo(session) if session else Repo()

    try:
        file_name = path.name
        panel_name = path.stem
        current_hash = calculate_sha256(path)

        panel = repo.get_panel_by_file_name(file_name) or repo.get_or_create_panel(
            file_name=file_name, panel_name=panel_name
        )

        previous_hash = repo.get_panel_hash(panel.id)
        if previous_hash == current_hash:
            if repo.session:
                repo.session.commit()
            return None

        previous_snapshot = repo.get_panel_snapshot(panel.id)
        current_snapshot = extract_qvf_snapshot(path)
        diff = compute_diff(previous_snapshot, current_snapshot, key_field="filename")

        repo.upsert_panel_hash(panel.id, current_hash)
        repo.upsert_panel_snapshot(panel.id, current_snapshot)

        try:
            repo.session.commit()
        except Exception:
            repo.session.rollback()
            raise

        skip_notification = not any(diff.values())

        return CheckResult(
            panel_id=panel.id,
            panel_name=panel.name or panel_name,
            file_name=file_name,
            sha256=current_hash,
            previous_snapshot=previous_snapshot,
            current_snapshot=current_snapshot,
            diff=diff,
            first_run=previous_hash is None,
            skip_notification=skip_notification,
            qlik_app_id=None,
        )
    finally:
        repo.close()
        if session:
            session.close()


# -----------------------------------------------------------------------------
# Pipeline Engine: reaproveitando o mesmo diff/estrutura
# -----------------------------------------------------------------------------
def build_check_result_from_engine_snapshot(
    session: Session,
    panel_id: int,
    panel_name: str,
    qlik_app_id: str,
    current_snapshot: Dict[str, Any],
) -> CheckResult:
    """
    Versão "engine only" do pipeline:

    - Usa Repo para buscar hash/snapshot anteriores do painel.
    - Calcula um hash lógico do snapshot atual.
    - Aplica compute_diff usando 'id' como chave.
    - Não faz commit; deixa o controle de transação para o chamador.
    """
    repo = Repo(session)

    previous_hash = repo.get_panel_hash(panel_id)
    previous_snapshot = repo.get_panel_snapshot(panel_id)

    # Hash lógico baseado no snapshot da Engine (manifest + app_id)
    snapshot_for_hash = {
        "app_id": qlik_app_id,
        "manifest": current_snapshot.get("manifest", []),
    }
    current_hash = hashlib.sha256(
        json.dumps(snapshot_for_hash, sort_keys=True).encode("utf-8")
    ).hexdigest()

    # Se o hash não mudou, ainda assim atualizamos snapshot, mas provavelmente
    # o watcher vai acabar pulando notificação.
    diff = compute_diff(previous_snapshot, current_snapshot, key_field="id")

    repo.upsert_panel_hash(panel_id, current_hash)
    repo.upsert_panel_snapshot(panel_id, current_snapshot)

    # Commit fica a cargo de quem chamou (watch.process_once)
    skip_notification = not any(diff.values())

    return CheckResult(
        panel_id=panel_id,
        panel_name=panel_name,
        file_name=None,
        sha256=current_hash,
        previous_snapshot=previous_snapshot,
        current_snapshot=current_snapshot,
        diff=diff,
        first_run=previous_hash is None,
        skip_notification=skip_notification,
        qlik_app_id=qlik_app_id,
    )
