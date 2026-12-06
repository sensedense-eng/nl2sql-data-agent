import datetime as dt
import decimal
import uuid

from data_agent.trace.recorder import MAX_TEXT, RunTrace, json_safe


def test_json_safe_values():
    u = uuid.uuid4()
    out = json_safe({"d": decimal.Decimal("12.50"), "t": dt.datetime(2017, 1, 2, 3, 4, 5),
                     "day": dt.date(2017, 1, 2), "td": dt.timedelta(days=1), "u": u, "rows": [(1, "a")]})
    assert out == {"d": 12.5, "t": "2017-01-02T03:04:05", "day": "2017-01-02", "td": 86400.0,
                   "u": str(u), "rows": [[1, "a"]]}


def test_long_text_truncated():
    assert len(json_safe("x" * (MAX_TEXT + 50))) < MAX_TEXT + 20


def test_steps_numbered_in_order():
    run = RunTrace(source="test", role="hq", question="q", config={})
    run.step("generate", output={"sql": "SELECT 1"})
    run.step("guard", output={"ok": True})
    assert [(s.seq, s.step_type) for s in run.steps] == [(1, "generate"), (2, "guard")]
