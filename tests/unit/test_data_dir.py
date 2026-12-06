from setup_db import ROOT, data_dir


def test_default_is_data_raw(monkeypatch):
    monkeypatch.delenv("DATA_AGENT_DATA_DIR", raising=False)
    assert data_dir() == ROOT / "data" / "raw"


def test_relative_env_is_taken_from_repo_root(monkeypatch):
    monkeypatch.setenv("DATA_AGENT_DATA_DIR", "tests/fixtures/olist_mini")
    assert data_dir() == ROOT / "tests" / "fixtures" / "olist_mini"
    assert (data_dir() / "olist_orders_dataset.csv").exists()


def test_absolute_env_is_kept(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_AGENT_DATA_DIR", str(tmp_path))
    assert data_dir() == tmp_path
