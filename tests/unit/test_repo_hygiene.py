"""Stage 0: secrets and data stay out of git; superuser credentials never land in files."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]

ALLOWED_ENV_KEYS = {
    "LLM_PROVIDER", "LLM_THINKING",
    "GEMINI_API_KEY", "GEMINI_BASE_URL", "GEMINI_MODEL",
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
    "PG_HOST", "PG_PORT",
    "AGENT_HQ_PASSWORD", "AGENT_SP_PASSWORD", "AGENT_RJ_PASSWORD",
    "META_RW_PASSWORD", "BIRD_RO_PASSWORD", "BIRD_OWNER_PASSWORD",
    "AGENT_NOPOLICY_PASSWORD",  # test-only account (default-deny tests)
    # stage 4 services: demo API tokens (D10) and non-secret service settings
    "API_TOKEN_HQ", "API_TOKEN_SP", "API_TOKEN_RJ",
    "SERVICE_LLM_PROVIDER", "SERVICE_LLM_THINKING", "SERVICE_BUDGET_USD", "SERVICE_BUDGET_SINCE", "SERVICE_MAX_OUTPUT_TOKENS",
    "API_HOST", "API_PORT", "API_URL", "API_CORS_ORIGINS", "API_TIMEOUT_S", "API_RATE_PER_MIN", "CACHE_TTL_S", "JOB_LEASE_S", "JOB_MAX_QUEUED", "JOB_POLL_S",
    "POOL_MAX_SIZE",
}


@pytest.mark.parametrize("path", [
    ".env", "data/raw/olist_orders_dataset.csv", "data/bird/BIRD_dev.sql", ".venv/x",
])
def test_path_is_git_ignored(path):
    r = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
    assert r.returncode == 0, f"{path} is not ignored by git"


@pytest.mark.parametrize("path", [".env.example", "db/00_roles.sql", "scripts/setup_db.py"])
def test_path_is_not_ignored(path):
    r = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
    assert r.returncode == 1, f"{path} should be tracked"


def test_env_example_has_no_values_for_secrets():
    env = dotenv_values(ROOT / ".env.example")
    for key, value in env.items():
        if key.endswith("_PASSWORD") or key.endswith("_KEY") or key.startswith("API_TOKEN_"):
            assert not value, f"{key} must be empty in .env.example"


@pytest.mark.parametrize("name", [".env", ".env.example"])
def test_env_contains_only_low_privilege_keys(name):
    path = ROOT / name
    if not path.exists():
        pytest.skip(f"{name} not created yet")
    keys = set(dotenv_values(path))
    assert keys <= ALLOWED_ENV_KEYS, f"unexpected keys: {keys - ALLOWED_ENV_KEYS}"
    assert not any(re.search(r"SUPER|POSTGRES_PASSWORD|^PGPASSWORD$", k) for k in keys)


def test_sql_files_contain_no_passwords():
    for f in (ROOT / "db").glob("*.sql"):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"PASSWORD\s+'", text, re.I), f"{f.name} contains a password literal"
