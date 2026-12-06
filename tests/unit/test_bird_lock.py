"""BIRD data lock: entries are well-formed and verify() fails closed on size / digest / missing file."""
from __future__ import annotations

import hashlib

import pytest

from data_agent.bird.lock import REAL_LOCK_PATH, LockError, load_lock, verify
from setup_bird import expected_rows


def test_lock_shape():
    lock = load_lock(REAL_LOCK_PATH)    # the committed lock, also when CI points LOCK_PATH at the fixture
    assert lock["sources"]["hf"]["commit"] == "5b256b5a9c17478f06ed6912612e9a14d17065c8"
    assert lock["questions"] in lock["files"]
    for rel, e in lock["files"].items():
        assert set(e) == {"bytes", "sha256"} and len(e["sha256"]) == 64, rel
    assert lock["import"]["removed_owner_to"]["count"] == 99
    rows = expected_rows(lock)
    assert len(rows) == 75 and sum(rows.values()) == lock["import"]["copy_rows_total"]


def test_verify_fails_closed(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"abc")
    good = {"files": {"a.txt": {"bytes": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}}}
    assert verify("a.txt", lock=good, base=tmp_path) == f
    with pytest.raises(LockError, match="sha256"):
        verify("a.txt", lock={"files": {"a.txt": {"bytes": 3, "sha256": "0" * 64}}}, base=tmp_path)
    with pytest.raises(LockError, match="bytes"):
        verify("a.txt", lock={"files": {"a.txt": {"bytes": 4, "sha256": "0" * 64}}}, base=tmp_path)
    with pytest.raises(LockError, match="not in"):
        verify("b.txt", lock=good, base=tmp_path)
    with pytest.raises(LockError, match="missing"):
        verify("a.txt", lock=good, base=tmp_path / "nowhere")
