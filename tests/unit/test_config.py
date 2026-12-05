from __future__ import annotations

import pytest

from data_agent import config
from data_agent.config import APP_ROLES, ConfigError, Secret, load_settings, resolve_role

FAKE = "fake-value-" + "do-not-print-1234"


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    for k in config.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)

    def make(*lines: str):
        p = tmp_path / ".env"
        p.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        return p
    return make


def test_missing_llm_keys_named_without_values(env_file):
    s = load_settings(env_file("LLM_PROVIDER=gemini", f"AGENT_HQ_PASSWORD={FAKE}", f"DEEPSEEK_API_KEY={FAKE}"))
    with pytest.raises(ConfigError) as e:
        s.llm()
    assert "GEMINI_API_KEY" in str(e.value) and "GEMINI_MODEL" in str(e.value)
    assert FAKE not in str(e.value)


def test_missing_provider_named(env_file):
    with pytest.raises(ConfigError, match="LLM_PROVIDER"):
        load_settings(env_file()).llm()


def test_unknown_provider_rejected(env_file):
    with pytest.raises(ConfigError, match="LLM_PROVIDER"):
        load_settings(env_file("LLM_PROVIDER=openai"))


def test_missing_password_names_key(env_file):
    s = load_settings(env_file("PG_PORT=5432"))
    with pytest.raises(ConfigError, match="AGENT_SP_PASSWORD"):
        s.password("agent_sp")


def test_secrets_never_in_repr(env_file):
    s = load_settings(env_file("LLM_PROVIDER=gemini", f"GEMINI_API_KEY={FAKE}", f"AGENT_HQ_PASSWORD={FAKE}",
                               "GEMINI_MODEL=m"))
    cfg = s.llm()
    for text in (repr(s), str(s), repr(cfg), str(cfg), repr(s.password("agent_hq")), f"{cfg.api_key}"):
        assert FAKE not in text
    assert s.password("agent_hq").get() == FAKE and cfg.api_key.get() == FAKE


def test_each_provider_reads_its_own_keys(env_file):
    s = load_settings(env_file("LLM_PROVIDER=deepseek", f"GEMINI_API_KEY={FAKE}", "GEMINI_MODEL=g-model",
                               f"DEEPSEEK_API_KEY={FAKE}x", "DEEPSEEK_MODEL=d-model"))
    d, g = s.llm(), s.llm("gemini")
    assert (d.provider, d.model, d.base_url, d.api_key.get()) == ("deepseek", "d-model", "https://api.deepseek.com",
                                                                  FAKE + "x")
    assert (g.provider, g.model, g.api_key.get()) == ("gemini", "g-model", FAKE)
    assert g.base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert s.has_llm("gemini") and s.has_llm("deepseek")


@pytest.mark.parametrize("provider,lowest", [("gemini", "low"), ("deepseek", "off")])
def test_thinking_default_is_lowest_level(env_file, provider, lowest):
    assert load_settings(env_file(f"LLM_PROVIDER={provider}", "LLM_THINKING=")).llm_thinking == lowest


@pytest.mark.parametrize("provider,raw,expected", [
    ("gemini", "HIGH", "high"), ("gemini", "xhigh", "xhigh"), ("deepseek", "off", "off"), ("deepseek", "max", "max")])
def test_thinking_level(env_file, provider, raw, expected):
    assert load_settings(env_file(f"LLM_PROVIDER={provider}", f"LLM_THINKING={raw}")).llm_thinking == expected


@pytest.mark.parametrize("provider,raw", [("gemini", "off"), ("gemini", "none"), ("deepseek", "medium"),
                                          ("deepseek", "on")])
def test_invalid_thinking_rejected(env_file, provider, raw):
    # Gemini 3+ cannot switch thinking off; DeepSeek has no "medium" level
    with pytest.raises(ConfigError, match="LLM_THINKING"):
        load_settings(env_file(f"LLM_PROVIDER={provider}", f"LLM_THINKING={raw}"))


def test_other_provider_uses_its_own_lowest_level(env_file):
    s = load_settings(env_file("LLM_PROVIDER=gemini", "LLM_THINKING=high", "DEEPSEEK_API_KEY=k", "DEEPSEEK_MODEL=m"))
    assert s.llm_thinking == "high"
    assert s.llm("deepseek").thinking == "off"


def test_model_not_hardcoded(env_file):
    assert load_settings(env_file()).models == {"gemini": None, "deepseek": None}
    assert load_settings(env_file("GEMINI_MODEL=some-model")).models["gemini"] == "some-model"


def test_process_env_overrides_file(env_file, monkeypatch):
    p = env_file("PG_PORT=5432")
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
