from __future__ import annotations

import json
import zipfile

from qlik.qlik_client import extract_qvf_snapshot


def _write_qvf(path, sales: int) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metrics.json", json.dumps({"sales": sales}))
        archive.writestr("DocumentMetadata.xml", "<xml />")


def test_extract_qvf_snapshot_zip(test_env):
    qvf_path = test_env / "Demo.qvf"
    _write_qvf(qvf_path, 100)

    snapshot = extract_qvf_snapshot(qvf_path)

    filenames = {entry["filename"] for entry in snapshot["manifest"]}
    assert "metrics.json" in filenames
    assert snapshot["file_count"] == len(snapshot["manifest"])
    assert "DocumentMetadata.xml" in snapshot["metadata_snippets"]


def test_extract_qvf_snapshot_non_zip(test_env):
    plain_path = test_env / "Plain.qvf"
    plain_path.write_text("conteúdo não zip", encoding="utf-8")

    snapshot = extract_qvf_snapshot(plain_path)

    assert snapshot["manifest"][0]["filename"] == "__QVF_FILE__"
    assert snapshot["file_count"] == 1
