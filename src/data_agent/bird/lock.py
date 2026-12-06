"""BIRD data version lock: every BIRD input is checked against eval/bird/data_lock.json before use.

The lock holds only file names, sizes and sha256 digests (no data); it is committed. The data itself
lives in the git-ignored data/bird/ (bird_notes.md section 1).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from data_agent.config import PROJECT_ROOT

BIRD_DIR = PROJECT_ROOT / "data" / "bird"
LOCK_PATH = PROJECT_ROOT / "eval" / "bird" / "data_lock.json"


class LockError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def load_lock(path: Path = LOCK_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def verify(rel: str, *, lock: dict[str, Any] | None = None, base: Path = BIRD_DIR) -> Path:
    """Return base/rel if its size and sha256 match the lock entry, else raise LockError."""
    lock = lock or load_lock()
    entry = lock["files"].get(rel)
    if entry is None:
        raise LockError(f"{rel} is not in {LOCK_PATH.name}")
    path = base / rel
    if not path.exists():
        raise LockError(f"missing {path}")
    size = path.stat().st_size
    if size != entry["bytes"]:
        raise LockError(f"{rel}: {size} bytes, lock says {entry['bytes']}")
    digest = sha256_file(path)
    if digest != entry["sha256"]:
        raise LockError(f"{rel}: sha256 {digest}, lock says {entry['sha256']}")
    return path
