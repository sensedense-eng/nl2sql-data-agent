"""The local BIRD import (scripts/setup_bird.ps1) as bird_ro: tables, row counts, privileges, timeout.

Same checks as `setup_bird.py --verify`; needs the real import, so marked bird_full (not in CI).
"""
from __future__ import annotations

import pytest

from setup_bird import READER_KEY, verify_import

from conftest import ENV
from data_agent.bird.lock import load_lock

pytestmark = [pytest.mark.integration, pytest.mark.bird_full]


def test_import_verifies_as_bird_ro():
    password = ENV.get(READER_KEY)
    if not password:
        pytest.fail(f"{READER_KEY} missing in .env")
    evidence = verify_import(ENV.get("PG_HOST") or "localhost", int(ENV.get("PG_PORT") or 5432),
                             password, load_lock(), slow=True)
    assert any("all counts equal" in line for line in evidence)
    assert any("can login = False" in line for line in evidence), "bird_owner must be NOLOGIN after setup"
