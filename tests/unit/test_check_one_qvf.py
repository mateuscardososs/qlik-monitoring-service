from __future__ import annotations

import json
import zipfile

from utils.database import get_session
from qlik.qlik_client import check_one_qvf


def _write_qvf(path, sales: int) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metrics.json", json.dumps({"sales": sales}))
        archive.writestr("DocumentMetadata.xml", "<xml />")


def test_check_one_qvf_lifecycle(test_env):
    qvf_path = test_env / "Painel.qvf"
    session_factory = get_session

    _write_qvf(qvf_path, 100)

    first_result = check_one_qvf(str(qvf_path), session_factory=session_factory)
    assert first_result is not None
    assert first_result.first_run is True
    assert first_result.skip_notification is False

    no_change = check_one_qvf(str(qvf_path), session_factory=session_factory)
    assert no_change is None

    _write_qvf(qvf_path, 150)

    updated_result = check_one_qvf(str(qvf_path), session_factory=session_factory)
    assert updated_result is not None
    assert updated_result.first_run is False
    assert updated_result.skip_notification is False
