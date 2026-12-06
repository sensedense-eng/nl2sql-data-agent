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
    "LLM_PROVIDER", "LLM_THINKING",
    "GEMINI_API_KEY", "GEMINI_BASE_URL", "GEMINI_MODEL",
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
    "PG_HOST", "PG_PORT", *PASSWORD_KEYS.values(),
]


@dataclass(frozen=True)
class ProviderSpec:
    """One OpenAI-compatible LLM provider. Thinking levels checked against the official docs on 2026-12-06
    (decision log L28): Gemini 3+/4 cannot switch thinking off, only pick a reasoning_effort level;
    DeepSeek switches thinking on/off and, when on, also takes reasoning_effort low/high/max."""
    name: str
    key_env: str
    model_env: str
    base_url_env: str
    default_base_url: str
    thinking_levels: tuple[str, ...]
    default_thinking: str  # lowest level, used during development
    # Sampling temperature sent with every request; None = not sent. Gemini 3.6+/4 docs: "Remove temperature,
    # top_p and top_k from requests" (in-range values are ignored by the server), decision log L33.
    temperature: float | None


PROVIDERS: dict[str, ProviderSpec] = {
    "gemini": ProviderSpec("gemini", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL",
                           "https://generativelanguage.googleapis.com/v1beta/openai/",
                           ("minimal", "low", "medium", "high", "xhigh"), "low", None),
    "deepseek": ProviderSpec("deepseek", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL",
                             "https://api.deepseek.com", ("off", "low", "high", "max"), "off", 0.0),
}


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    api_key: "Secret" = field(repr=False)
    model: str
    thinking: str
    temperature: float | None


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


def _thinking_for(spec: ProviderSpec, raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return spec.default_thinking
    v = raw.strip().lower()
    if v not in spec.thinking_levels:
        raise ConfigError(f"LLM_THINKING for {spec.name} must be one of: {', '.join(spec.thinking_levels)}")
    return v


@dataclass(frozen=True)
class Settings:
    llm_provider: str | None
    llm_thinking: str | None  # resolved level for llm_provider (None when no provider is set)
    api_keys: dict[str, Secret] = field(repr=False)  # provider -> key
    base_urls: dict[str, str]
    models: dict[str, str | None]
    pg_host: str
    pg_port: int
    passwords: dict[str, Secret] = field(repr=False)
    # SQL guard / executor defaults (design §2.1 G10, §2.2)
    default_limit: int = 1000
    max_limit: int = 1000
    statement_timeout_ms: int = 5000
    display_rows: int = 50

    def has_llm(self, provider: str) -> bool:
        return bool(self.api_keys.get(provider)) and bool(self.models.get(provider))

    def llm(self, provider: str | None = None) -> LLMConfig:
        """Resolved config for `provider` (default: LLM_PROVIDER). Errors name keys, never values."""
        name = provider or self.llm_provider
        if not name:
            raise ConfigError("missing in .env: LLM_PROVIDER")
        spec = PROVIDERS.get(name)
        if spec is None:
            raise ConfigError(f"LLM_PROVIDER must be one of: {', '.join(PROVIDERS)}")
        missing = [k for k, ok in ((spec.key_env, self.api_keys.get(name)),
                                   (spec.model_env, self.models.get(name))) if not ok]
        if missing:
            raise ConfigError(f"missing in .env: {', '.join(missing)}")
        thinking = self.llm_thinking if name == self.llm_provider else spec.default_thinking
        return LLMConfig(name, self.base_urls[name], self.api_keys[name], self.models[name],  # type: ignore[arg-type]
                         thinking or spec.default_thinking, spec.temperature)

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
    provider = (get("LLM_PROVIDER") or "").strip().lower() or None
    if provider is not None and provider not in PROVIDERS:
        raise ConfigError(f"LLM_PROVIDER must be one of: {', '.join(PROVIDERS)}")
    return Settings(
        llm_provider=provider,
        llm_thinking=_thinking_for(PROVIDERS[provider], get("LLM_THINKING")) if provider else None,
        api_keys={n: Secret(v) for n, s in PROVIDERS.items() if (v := get(s.key_env))},
        base_urls={n: get(s.base_url_env, s.default_base_url) for n, s in PROVIDERS.items()},  # type: ignore[misc]
        models={n: get(s.model_env) for n, s in PROVIDERS.items()},
        pg_host=get("PG_HOST", "localhost"),  # type: ignore[arg-type]
        pg_port=port,
        passwords={acct: Secret(v) for acct, key in PASSWORD_KEYS.items() if (v := get(key))},
    )
