from qlik.qlik_client import compute_diff


def test_compute_diff_detects_added_removed_and_changed():
    previous = {
        "manifest": [
            {"filename": "a.txt", "file_size": 10, "crc": "aaaa"},
            {"filename": "b.txt", "file_size": 5, "crc": "bbbb"},
        ]
    }
    current = {
        "manifest": [
            {"filename": "a.txt", "file_size": 12, "crc": "cccc"},
            {"filename": "c.txt", "file_size": 7, "crc": "dddd"},
        ]
    }

    diff = compute_diff(previous, current)

    assert len(diff["added"]) == 1
    assert diff["added"][0]["filename"] == "c.txt"
    assert len(diff["removed"]) == 1
    assert diff["removed"][0]["filename"] == "b.txt"
    assert len(diff["changed"]) == 1
    assert diff["changed"][0]["filename"] == "a.txt"
