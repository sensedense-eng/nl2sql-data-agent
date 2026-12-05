from __future__ import annotations

import pytest

from data_agent import config
from data_agent.config import APP_ROLES, ConfigError, Secret, load_settings, resolve_role

FAKE = "fake-value-" + "do-not-print-1234"


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    for k in config.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)

    def make(text: str):
        p = tmp_path / ".env"
        p.write_text(text, encoding="utf-8")
        return p
    return make


def test_missing_llm_keys_named_without_values(env_file):
    s = load_settings(env_file(f"AGENT_HQ_PASSWORD={FAKE}\n"))
    with pytest.raises(ConfigError) as e:
        s.require_llm()
    assert "DEEPSEEK_API_KEY" in str(e.value) and "DEEPSEEK_MODEL" in str(e.value)
    assert FAKE not in str(e.value)


def test_missing_password_names_key(env_file):
    s = load_settings(env_file("PG_PORT=5432\n"))
    with pytest.raises(ConfigError, match="AGENT_SP_PASSWORD"):
        s.password("agent_sp")


def test_secrets_never_in_repr(env_file):
    s = load_settings(env_file(f"DEEPSEEK_API_KEY={FAKE}\nAGENT_HQ_PASSWORD={FAKE}\nDEEPSEEK_MODEL=m\n"))
    assert FAKE not in repr(s) and FAKE not in str(s)
    assert FAKE not in repr(s.password("agent_hq")) and FAKE not in f"{s.deepseek_api_key}"
    assert s.password("agent_hq").get() == FAKE


@pytest.mark.parametrize("raw,expected", [("off", False), ("on", True), ("", False), ("TRUE", True)])
def test_thinking_flag(env_file, raw, expected):
    assert load_settings(env_file(f"DEEPSEEK_THINKING={raw}\n")).deepseek_thinking is expected


def test_thinking_default_is_off(env_file):
    assert load_settings(env_file("")).deepseek_thinking is False


def test_invalid_thinking_rejected(env_file):
    with pytest.raises(ConfigError, match="DEEPSEEK_THINKING"):
        load_settings(env_file("DEEPSEEK_THINKING=maybe\n"))


def test_model_not_hardcoded(env_file):
    assert load_settings(env_file("")).deepseek_model is None
    assert load_settings(env_file("DEEPSEEK_MODEL=some-model\n")).deepseek_model == "some-model"


def test_process_env_overrides_file(env_file, monkeypatch):
    p = env_file("PG_PORT=5432\n")
    monkeypatch.setenv("PG_PORT", "6543")
    assert load_settings(p).pg_port == 6543


# ---- decision Q2: the test-only account is not part of the app role mapping
def test_nopolicy_not_in_app_roles():
    assert "agent_nopolicy" not in APP_ROLES.values()
    assert not any("nopolicy" in k for k in APP_ROLES)
    assert "agent_nopolicy" not in config.PASSWORD_KEYS


@pytest.mark.parametrize("role", ["nopolicy", "agent_nopolicy", "agent_hq", "postgres", "olist_owner", "meta_rw", ""])
def test_resolve_role_refuses_non_app_roles(role):
    with pytest.raises(ConfigError, match="unknown role"):
        resolve_role(role)


@pytest.mark.parametrize("role,account", list(APP_ROLES.items()))
def test_resolve_role_maps_app_roles(role, account):
    assert resolve_role(role) == account


def test_secret_bool():
    assert Secret("x") and not Secret("")
