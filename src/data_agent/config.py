"""Settings from .env (and the process environment, which wins, for CI).

Secrets are wrapped in `Secret` so they never appear in repr(), logs or tracebacks.
Error messages name missing keys but never print values.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Application role -> PostgreSQL login account. This is the ONLY mapping the app uses.
# The test-only account agent_nopolicy is deliberately absent (decision Q2).
APP_ROLES: dict[str, str] = {"hq": "agent_hq", "sp": "agent_sp", "rj": "agent_rj"}

PASSWORD_KEYS: dict[str, str] = {
    "agent_hq": "AGENT_HQ_PASSWORD",
    "agent_sp": "AGENT_SP_PASSWORD",
    "agent_rj": "AGENT_RJ_PASSWORD",
    "meta_rw": "META_RW_PASSWORD",
    "bird_ro": "BIRD_RO_PASSWORD",
}

ENV_KEYS = [
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_THINKING",
    "PG_HOST", "PG_PORT", *PASSWORD_KEYS.values(),
]


class ConfigError(Exception):
    """Configuration is missing or invalid. Messages contain key names only."""


class Secret:
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def get(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    __str__ = __repr__

    def __bool__(self) -> bool:
        return bool(self._value)


def _parse_bool(key: str, raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    v = raw.strip().lower()
    if v in {"on", "true", "1", "yes", "enabled"}:
        return True
    if v in {"off", "false", "0", "no", "disabled"}:
        return False
    raise ConfigError(f"{key} must be on/off")


@dataclass(frozen=True)
class Settings:
    deepseek_api_key: Secret | None
    deepseek_base_url: str
    deepseek_model: str | None
    deepseek_thinking: bool
    pg_host: str
    pg_port: int
    passwords: dict[str, Secret] = field(repr=False)
    # SQL guard / executor defaults (design §2.1 G10, §2.2)
    default_limit: int = 1000
    max_limit: int = 1000
    statement_timeout_ms: int = 5000
    display_rows: int = 50

    def require_llm(self) -> tuple[Secret, str]:
        missing = [k for k, v in (("DEEPSEEK_API_KEY", self.deepseek_api_key),
                                  ("DEEPSEEK_MODEL", self.deepseek_model)) if not v]
        if missing:
            raise ConfigError(f"missing in .env: {', '.join(missing)}")
        return self.deepseek_api_key, self.deepseek_model  # type: ignore[return-value]

    def password(self, account: str) -> Secret:
        key = PASSWORD_KEYS.get(account)
        if key is None:
            raise ConfigError(f"unknown database account: {account}")
        secret = self.passwords.get(account)
        if not secret:
            raise ConfigError(f"missing in .env: {key} (run scripts/setup_db.ps1)")
        return secret


def resolve_role(role: str) -> str:
    """Map an application role name to its login account; anything else is refused."""
    account = APP_ROLES.get(role)
    if account is None:
        raise ConfigError(f"unknown role {role!r}; allowed: {', '.join(APP_ROLES)}")
    return account


def load_settings(env_path: Path | None = None) -> Settings:
    path = env_path or PROJECT_ROOT / ".env"
    values: dict[str, str | None] = dict(dotenv_values(path)) if path.exists() else {}
    for key in ENV_KEYS:
        if key in os.environ:
            values[key] = os.environ[key]

    def get(key: str, default: str | None = None) -> str | None:
        v = values.get(key)
        return v if v not in (None, "") else default

    try:
        port = int(get("PG_PORT", "5432"))  # type: ignore[arg-type]
    except ValueError as e:
        raise ConfigError("PG_PORT must be an integer") from e
    api_key = get("DEEPSEEK_API_KEY")
    return Settings(
        deepseek_api_key=Secret(api_key) if api_key else None,
        deepseek_base_url=get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),  # type: ignore[arg-type]
        deepseek_model=get("DEEPSEEK_MODEL"),
        deepseek_thinking=_parse_bool("DEEPSEEK_THINKING", get("DEEPSEEK_THINKING"), default=False),
        pg_host=get("PG_HOST", "localhost"),  # type: ignore[arg-type]
        pg_port=port,
        passwords={acct: Secret(v) for acct, key in PASSWORD_KEYS.items() if (v := get(key))},
    )
