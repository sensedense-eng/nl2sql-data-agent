"""Stage 4 Docker Compose: static checks (Docker is not installed locally; CI's compose job runs the stack)."""
from pathlib import Path

import yaml

from data_agent.config import load_settings

ROOT = Path(__file__).parents[2]


def test_dockerignore_is_a_whitelist_without_env_or_data():
    lines = [l.strip() for l in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines[0] == "*"
    allowed = [l[1:] for l in lines if l.startswith("!")]
    assert ".env" not in allowed and not any(a.startswith(("data", ".venv", ".git")) for a in allowed)
    assert ".env.example" in allowed
    assert [a for a in allowed if "fixtures" in a] == ["tests/fixtures/olist_mini/"]


def test_dockerfile_copies_no_env_and_runs_unprivileged():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    copies = [l for l in text.splitlines() if l.startswith("COPY")]
    assert not any(" .env " in l or l.rstrip().endswith(" .env") or "data/" in l for l in copies)
    assert "USER app" in text


def test_compose_ports_bind_to_loopback_and_superuser_stays_in_init():
    c = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = c["services"]
    assert set(services) == {"postgres", "init", "api", "worker", "streamlit"}
    for name, svc in services.items():
        for p in svc.get("ports", []):
            assert str(p).startswith("127.0.0.1:"), (name, p)
        env = svc.get("environment", {})
        if name not in ("init", "postgres"):
            assert "PGPASSWORD" not in env and "POSTGRES_PASSWORD" not in env, name
    assert "ports" not in services["postgres"]
    assert services["init"]["command"][-1].count("tests/fixtures/olist_mini") == 1


def test_runtime_files_the_services_read_are_in_the_image():
    """Files read relative to the project root at service start-up (CI compose run 48623507435 failed on one)."""
    from data_agent.llm.budget import PRICES_PATH
    from data_agent.schema.catalog import DEFAULT_SEMANTIC
    from data_agent.schema.glossary import DEFAULT_GLOSSARY
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    allowed = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for p in (DEFAULT_SEMANTIC, DEFAULT_GLOSSARY, PRICES_PATH):
        rel = p.relative_to(ROOT).as_posix()
        assert f"COPY {rel} ./{rel}" in text and f"!{rel}" in allowed, rel


def test_env_file_can_live_outside_the_project(tmp_path, monkeypatch):
    f = tmp_path / "secrets.env"
    f.write_text("PG_HOST=db.internal\nAPI_PORT=9000\n", encoding="utf-8")
    monkeypatch.setenv("DATA_AGENT_ENV_FILE", str(f))
    monkeypatch.delenv("PG_HOST", raising=False)
    s = load_settings()
    assert s.pg_host == "db.internal" and s.service_value("API_PORT", "") == "9000"
