"""Stage 4 U1: lock-file platform markers, service settings and demo API tokens."""
import subprocess
import sys
from pathlib import Path

from data_agent.config import API_TOKEN_KEYS, SERVICE_KEYS, load_settings

ROOT = Path(__file__).resolve().parents[2]


def test_lock_files_keep_windows_only_markers():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "lock_markers.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_env_example_lists_service_keys_without_values_for_tokens():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in [*API_TOKEN_KEYS.values(), *SERVICE_KEYS]:
        assert f"\n{key}=" in text, key
    for key in API_TOKEN_KEYS.values():
        assert f"\n{key}=\n" in text, f"{key} must be empty in the example"
    assert "\nAPI_HOST=127.0.0.1\n" in text and "\nAPI_CORS_ORIGINS=\n" in text


def test_tokens_and_service_values_load(tmp_path):
    env = tmp_path / ".env"
    env.write_text("API_TOKEN_SP=abc\nAPI_PORT=9000\n", encoding="utf-8")
    s = load_settings(env)
    assert set(s.api_tokens) >= {"sp"} and s.api_tokens["sp"].get() == "abc"
    assert "abc" not in repr(s)
    assert s.service_value("API_PORT", "8000") in ("9000", s.service.get("API_PORT"))
    assert s.service_value("NOT_SET_KEY", "x") == "x"
