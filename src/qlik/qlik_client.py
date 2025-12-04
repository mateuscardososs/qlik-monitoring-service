from __future__ import annotations

import hashlib
import logging
import os
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from zipfile import BadZipFile, ZipFile

from sqlalchemy.orm import Session

from utils.repo import Repo

logger = logging.getLogger(__name__)

METADATA_CANDIDATES = ("LoadModel.json", "LoadScript.txt", "DocumentMetadata.xml")
CHUNK_SIZE = 65_536
SNIPPET_LIMIT = 256_000


@dataclass(frozen=True)
class CheckResult:
    """Represents the processing outcome for a single QVF file."""

    panel_id: int
    panel_name: str
    file_name: str
    sha256: str
    previous_snapshot: Optional[Dict[str, Any]]
    current_snapshot: Dict[str, Any]
    diff: Dict[str, list[Dict[str, Any]]]
    first_run: bool
    skip_notification: bool


def calculate_sha256(path: Path) -> str:
    """Return the SHA256 digest for a filesystem path."""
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


def extract_qvf_snapshot(path: Path) -> Dict[str, Any]:
    """
    Generate a snapshot describing the contents of a QVF.

    - Se for ZIP: lista o manifest interno e extrai snippets de metadados.
    - Se não for ZIP: cria um snapshot opaco com metadados do arquivo,
      representando-o como um único item lógico para permitir diffs e notificações.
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
    manifest: list[Dict[str, Any]] = []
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


def compute_diff(
    previous: Optional[Dict[str, Any]], current: Dict[str, Any]
) -> Dict[str, list[Dict[str, Any]]]:
    """Compare two snapshots and return added/removed/changed manifest entries."""
    prev_manifest = (
        previous.get("manifest", []) if previous and not previous.get("error") else []
    )
    curr_manifest = current.get("manifest", [])

    prev_index = {item["filename"]: item for item in prev_manifest}
    curr_index = {item["filename"]: item for item in curr_manifest}

    added = [curr_index[name] for name in curr_index.keys() - prev_index.keys()]
    removed = [prev_index[name] for name in prev_index.keys() - curr_index.keys()]

    changed: list[Dict[str, Any]] = []
    for name in curr_index.keys() & prev_index.keys():
        before = prev_index[name]
        after = curr_index[name]
        if (
            before.get("crc") != after.get("crc")
            or before.get("file_size") != after.get("file_size")
        ):
            changed.append({"filename": name, "before": before, "after": after})

    return {"added": added, "removed": removed, "changed": changed}


def check_one_qvf(
    file_path: str,
    session_factory: Callable[[], Session] | None = None,
) -> Optional[CheckResult]:
    """
    Processa um único ficheiro QVF.

    - Só processa se existir painel cadastrado no banco para esse file_name.
    - NÃO cria painel automaticamente.
    - Persiste hash e snapshot; retorna CheckResult quando houver alteração.
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(file_path)

    session = session_factory() if session_factory else None
    repo = Repo(session) if session else Repo()

    try:
        file_name = path.name
        panel_name = path.stem  # ainda útil para logs
        current_hash = calculate_sha256(path)

        # 👉 NOVO: só busca painel, não cria
        panel = repo.get_panel_by_file_name(file_name)
        if panel is None:
            logger.info(
                "Ignorando QVF %s: nenhum painel cadastrado no banco.",
                file_name,
                extra={"panel_id": "-", "file_name": file_name, "hash_prefix": "-"},
            )
            if repo.session:
                repo.session.commit()
            return None

        previous_hash = repo.get_panel_hash(panel.id)
        if previous_hash == current_hash:
            if repo.session:
                repo.session.commit()
            return None

        previous_snapshot = repo.get_panel_snapshot(panel.id)
        current_snapshot = extract_qvf_snapshot(path)
        diff = compute_diff(previous_snapshot, current_snapshot)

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
            panel_name=panel.name,
            file_name=file_name,
            sha256=current_hash,
            previous_snapshot=previous_snapshot,
            current_snapshot=current_snapshot,
            diff=diff,
            first_run=previous_hash is None,
            skip_notification=skip_notification,
        )
    finally:
        repo.close()
        if session:
            session.close()
