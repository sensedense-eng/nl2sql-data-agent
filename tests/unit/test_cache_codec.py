"""Stage 4 U3: result-cache value encoding and key (no database)."""
import datetime as dt
import decimal
import importlib.util
import json
import math
import uuid
from pathlib import Path

import pytest

from data_agent.cache.result_cache import BUMP_SQL, cache_key, decode, encode

VALUES = [None, True, 0, -7, 2**40, "SP", "", 1.5, float("inf"), decimal.Decimal("143.12"),
          decimal.Decimal("0.0000"), dt.date(2017, 1, 1), dt.datetime(2017, 1, 1, 12, 30, 5, 123),
          dt.datetime(2017, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=-3))), dt.time(8, 15),
          dt.timedelta(days=2, seconds=5), uuid.UUID(int=5), b"\x00\xff", ["a", decimal.Decimal("1")]]


@pytest.mark.parametrize("v", VALUES, ids=[f"{type(v).__name__}-{i}" for i, v in enumerate(VALUES)])
def test_round_trip_keeps_type_and_value(v):
    back = decode(json.loads(json.dumps(encode(v))))
    if isinstance(v, list):
        assert back == v and type(back[1]) is decimal.Decimal
    else:
        assert back == v and type(back) is type(v)


def test_nan_round_trips():
    assert math.isnan(decode(json.loads(json.dumps(encode(float("nan"))))))


def test_unknown_type_is_refused():
    with pytest.raises(TypeError):
        encode(object())


def test_key_depends_on_every_part():
    base = ("olist", "agent_sp", "SELECT 1 LIMIT 1000", 1, "1000/10000")
    keys = {cache_key(*base)}
    for i, other in enumerate(["olist_inj", "agent_hq", "SELECT 2 LIMIT 1000", 2, "500/10000"]):
        parts = list(base)
        parts[i] = other
        keys.add(cache_key(*parts))
    assert len(keys) == 6


def test_setup_db_bumps_with_the_same_sql():
    spec = importlib.util.spec_from_file_location("setup_db", Path(__file__).parents[2] / "scripts" / "setup_db.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert BUMP_SQL == mod.BUMP_VERSION + " RETURNING version"


def test_evaluation_code_never_turns_the_cache_on():
    root = Path(__file__).parents[2]
    files = list((root / "eval").rglob("*.py")) + list((root / "src" / "data_agent" / "evaluation").rglob("*.py")) \
        + list((root / "src" / "data_agent" / "bird").rglob("*.py"))
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "ResultCache" not in text and "cache=" not in text, f
