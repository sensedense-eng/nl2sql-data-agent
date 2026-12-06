"""Executor.for_bird: bird_ro on database bird, search_path bird per transaction, read-only, not an app role."""
from __future__ import annotations

import pytest

from data_agent.config import APP_ROLES, ConfigError, load_settings
from data_agent.db.executor import Executor

pytestmark = [pytest.mark.integration, pytest.mark.bird_full]


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("bird_ro"):
        pytest.fail("BIRD_RO_PASSWORD missing in .env; run scripts/setup_bird.ps1 first")
    return s


def test_for_bird_resolves_unqualified_names_in_bird(settings):
    with Executor.for_bird(settings, max_rows=100_000, timeout_ms=30_000) as ex:
        r = ex.run("SELECT current_user, current_database(), current_schemas(false), "
                   "current_setting('transaction_read_only'), (SELECT COUNT(*) FROM superhero) > 0")
    assert r.ok, r.error_message
    assert r.rows == [("bird_ro", "bird", ["bird"], "on", True)]


def test_for_bird_is_read_only_and_cannot_reach_public(settings):
    with Executor.for_bird(settings, max_rows=100_000, timeout_ms=30_000) as ex:
        assert ex.run("CREATE TABLE x (i int)").error_class in {"read_only", "permission"}
        assert not ex.run("SELECT * FROM public.superhero").ok
        assert ex.run("SELECT 1").ok   # connection still usable


def test_bird_ro_is_not_an_app_role(settings):
    assert "bird_ro" not in APP_ROLES.values()
    with pytest.raises(ConfigError):
        Executor.for_role(settings, "bird_ro")
