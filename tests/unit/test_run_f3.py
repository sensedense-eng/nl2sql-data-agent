"""eval/run_f3.py without an LLM: configurations, budget projection, present-v2 loaded from history."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval"))
import run_f3  # noqa: E402


def test_each_configuration_changes_one_thing():
    assert run_f3.run_kwargs(run_f3.CONFIGS["A"]) == {}
    full, text = (run_f3.run_kwargs(run_f3.CONFIGS[c])["glossary"] for c in ("A+glossary", "A+glossary-text"))
    assert full.with_sql and not text.with_sql and full.sha256 == text.sha256
    assert run_f3.run_kwargs(run_f3.CONFIGS["D-all"]) == {"repair_on_error": True, "repair_on_empty": True}


def test_projection_uses_each_configurations_own_worst_run():
    assert run_f3.project(0.0, [], ["A", "B"], 0.01) == pytest.approx(0.01)
    done = [("A", 0.001), ("B", 0.003), ("A", 0.002)]
    assert run_f3.project(0.006, done, ["A", "B"], 0.01) == pytest.approx(0.021)
    assert run_f3.project(0.006, done, ["C"], 0.0) == pytest.approx(0.009)     # unknown: the highest of any


def test_present_v2_is_the_historic_version():
    known = subprocess.run(["git", "cat-file", "-e", run_f3.V2_COMMIT], cwd=ROOT, capture_output=True)
    if known.returncode:
        pytest.skip("shallow clone without the present-v2 commit")
    v2 = run_f3.present_v2()
    new = run_f3.conclude
    assert (v2.VERSION, new.VERSION) == ("present-v2", "present-v4")
    a, b = (m.build_messages("q", ["a"], [(1,)], scoped=True) for m in (v2, new))
    assert a[0] != b[0] and a[1] != b[1]
    assert run_f3.numcheck is new.numcheck        # the current modules are untouched
