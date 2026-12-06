import pytest

from conftest import connect
from data_agent.config import load_settings
from data_agent.trace.recorder import RunTrace, TraceRecorder

pytestmark = pytest.mark.integration


def test_flush_writes_run_steps_and_events():
    s = load_settings()
    run = RunTrace(source="test", role="sp", question="测试问题", config={"k": "v"})
    run.step("generate", output={"sql": "SELECT 1"}, tokens=10)
    run.step("guard", output={"ok": False, "rule_id": "G04"})
    run.security("ast", "G04", "DELETE FROM x", "forbidden")
    run.status, run.error_code = "rejected", "G04"
    assert TraceRecorder(s).flush(run) is None
    with connect("meta_rw", dbname="agent_meta") as conn:
        row = conn.execute("SELECT source, role, question, status, error_code FROM meta.query_run WHERE run_id = %s",
                           (run.run_id,)).fetchone()
        steps = conn.execute("SELECT seq, step_type FROM meta.trace_step WHERE run_id = %s ORDER BY seq",
                             (run.run_id,)).fetchall()
        ev = conn.execute("SELECT layer, rule_id FROM meta.security_event WHERE run_id = %s", (run.run_id,)).fetchall()
    assert row == ("test", "sp", "测试问题", "rejected", "G04")
    assert steps == [(1, "generate"), (2, "guard")]
    assert ev == [("ast", "G04")]


def test_flush_failure_is_reported_not_raised(monkeypatch):
    s = load_settings()
    rec = TraceRecorder(s)
    monkeypatch.setattr(rec, "_connect", lambda: (_ for _ in ()).throw(OSError("meta down")))
    err = rec.flush(RunTrace(source="test", role="hq", question=None, config={}))
    assert err and "meta down" in err
