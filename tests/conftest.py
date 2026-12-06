from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV = dotenv_values(ROOT / ".env") if (ROOT / ".env").exists() else {}
# Same rule as config.load_settings: the process environment wins (CI, or a throwaway local cluster).
ENV.update({k: os.environ[k] for k in ("PG_HOST", "PG_PORT") if k in os.environ})

ROLE_KEYS = {
    "agent_hq": "AGENT_HQ_PASSWORD",
    "agent_sp": "AGENT_SP_PASSWORD",
    "agent_rj": "AGENT_RJ_PASSWORD",
    "meta_rw": "META_RW_PASSWORD",
    "agent_nopolicy": "AGENT_NOPOLICY_PASSWORD",  # test-only
}


def connect(role: str, dbname: str = "olist") -> psycopg.Connection:
    password = ENV.get(ROLE_KEYS[role])
    if not password:
        pytest.skip(f"{ROLE_KEYS[role]} not in .env; run scripts/setup_db.ps1 first")
    return psycopg.connect(
        host=ENV.get("PG_HOST") or "localhost",
        port=int(ENV.get("PG_PORT") or 5432),
        user=role,
        password=password,
        dbname=dbname,
    )


@pytest.fixture(scope="session")
def hq_conn():
    conn = connect("agent_hq")
    yield conn
    conn.close()
