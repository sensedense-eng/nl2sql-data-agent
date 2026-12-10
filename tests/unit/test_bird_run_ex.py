"""BIRD runner (T6) with a fake executor: modes, per-item storage, resume, metric fields."""
from __future__ import annotations

import pytest

from data_agent.bird.data import BirdItem
from data_agent.bird.run_ex import MemoryStore, Prediction, guard_predictor, identical, raw_predictor, run
from data_agent.db.executor import ExecResult

TABLES = {"shop": ("orders", "items"), "zoo": ("animal",)}


class FakeEx:
    """Answers by SQL text; records the calls."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def run(self, query, *, max_rows=None, timeout_ms=None):
        self.calls.append((query, max_rows, timeout_ms))
        for key, res in self.answers.items():
            if key in query:
                rows = res() if callable(res) else res
                if isinstance(rows, ExecResult):
                    return rows
                return ExecResult(True, ["c"], rows[:max_rows], truncated=len(rows) > max_rows, duration_ms=5)
        return ExecResult(False, error_class="undefined_object", sqlstate="42P01", error_message="no such table")


ITEMS = [
    BirdItem(0, "shop", "q0", "", "SELECT COUNT(*) FROM orders", "simple"),
    BirdItem(1, "shop", "q1", "", "SELECT name FROM animal", "moderate"),            # other db's table
    BirdItem(2, "zoo", "q2", "", "SELECT broken FROM nowhere", "challenging"),       # gold fails
    BirdItem(3, "zoo", "q3", "", "SELECT pg_sleep(40) FROM animal", "challenging"),  # gold timeout
]
ANSWERS = {"pg_sleep": ExecResult(False, error_class="timeout", sqlstate="57014", error_message="canceled",
                                  duration_ms=30000),     # first: matched before "FROM animal"
           "COUNT(*) FROM orders": [(3,)], "FROM animal": [("cat",), ("dog",)]}


def go(mode, predictor, ex=None, store=None, items=ITEMS, **kw):
    store = store or MemoryStore()
    ex = ex or FakeEx(ANSWERS)
    rid, m = run(items, mode, ex, predictor, store, config_name=mode, config={}, subset_spec={}, dataset="d",
                 sha="s", **kw)
    return rid, m, store, ex


def test_selfcheck_raw_metric():
    rid, m, store, ex = go("selfcheck-raw", raw_predictor)
    assert store.runs[rid]["kind"] == "bird_selfcheck_raw" and len(store.runs[rid]["items"]) == 4
    assert m["n"] == 4 and m["correct"] == 2 and m["ex_official"] == 0.5          # gold failures score 0
    assert m["excluding_gold_failures"] == {"n": 2, "correct": 2, "ex_official": 1.0}
    assert [(g["item_id"], g["outcome"]) for g in m["gold_failures"]] == [("2", "gold_error"), ("3", "gold_timeout")]
    assert m["excluded"] == ["2", "3"] and m["not_identical"] == [] and m["wrong"] == []
    assert m["by_difficulty"]["simple"] == {"n": 1, "correct": 1, "ex_official": 1.0}
    assert all(timeout == 30_000 for _, _, timeout in ex.calls)


def test_selfcheck_guard_reports_rule_and_rewrite():
    _, m, store, ex = go("selfcheck-guard", guard_predictor(TABLES))
    assert m["guard_rejections"] == {"G07": ["1", "2"], "G08": ["3"]}   # counted even where gold failed
    assert m["outcomes"]["pred_rejected"] == 1 and m["rewritten"] == 1
    assert m["rewrite_kinds"] == {"G10": 1}
    rec0 = next(r for r in store.runs[next(iter(store.runs))]["items"] if r["item_id"] == "0")
    assert rec0["detail"]["identical"] is True and "LIMIT 100000" in rec0["detail"]["executed_sql"]
    assert ("SELECT COUNT(*) FROM orders", 10_000_000, 30_000) in ex.calls      # gold raw, no LIMIT


def test_filled_limit_counts_as_truncated():
    """The guard adds LIMIT 100000, so a real executor returns exactly 100000 rows, never more."""
    big = [(i,) for i in range(100_001)]

    class Limited(FakeEx):
        def run(self, query, *, max_rows=None, timeout_ms=None):
            r = super().run(query, max_rows=max_rows, timeout_ms=timeout_ms)
            if "LIMIT 100000" in query:
                return ExecResult(True, r.columns, r.rows[:100_000])
            return r
    items = [BirdItem(0, "shop", "q", "", "SELECT id FROM orders", "simple")]
    _, m, _, _ = go("selfcheck-guard", guard_predictor(TABLES), ex=Limited({"FROM orders": big}), items=items)
    assert m["pred_truncated"] == ["0"] and m["correct"] == 0


def test_truncated_pred_is_wrong():
    big = [(i,) for i in range(100_001)]
    items = [BirdItem(0, "shop", "q", "", "SELECT id FROM orders", "simple")]
    _, m, _, _ = go("selfcheck-guard", guard_predictor(TABLES), ex=FakeEx({"FROM orders": big}), items=items)
    assert m["pred_truncated"] == ["0"] and m["correct"] == 0 and m["gold_rows_over_eval_limit"] == ["0"]


def test_nondeterministic_gold_flagged():
    flips = iter([[(1,)], [(2,)]])
    items = [BirdItem(0, "shop", "q", "", "SELECT id FROM orders LIMIT 1", "simple")]
    _, m, _, _ = go("selfcheck-raw", raw_predictor, ex=FakeEx({"FROM orders": lambda: next(flips)}), items=items)
    assert m["wrong"] == ["0"] and m["not_identical"] == ["0"] and m["excluded"] == ["0"]


def test_over_combined_30s_counted():
    slow = ExecResult(True, ["c"], [(1,)], duration_ms=20_000)
    items = [BirdItem(0, "shop", "q", "", "SELECT 1 FROM orders", "simple")]
    _, m, _, _ = go("selfcheck-raw", raw_predictor, ex=FakeEx({"FROM orders": slow}), items=items)
    assert m["over_combined_30s"] == ["0"] and m["correct"] == 1


def test_resume_skips_stored_items():
    store = MemoryStore()
    rid, _, _, _ = go("selfcheck-raw", raw_predictor, store=store, items=ITEMS[:2])
    _, m, _, ex = go("selfcheck-raw", raw_predictor, store=store, resume=rid)
    assert len(store.runs[rid]["items"]) == 4 and m["n"] == 4
    assert not any("orders" in q for q, _, _ in ex.calls)                      # item 0 not re-run


def test_blocked_by_generation():
    def gen_fail(item, ex, eval_run_id):
        return Prediction(None, None, blocked_by="generation", message="no SQL in reply")
    _, m, store, _ = go("pipeline", gen_fail, items=ITEMS[:1])
    rec = store.runs[next(iter(store.runs))]["items"][0]
    assert rec["pred_status"] == "blocked" and m["outcomes"] == {"pred_rejected": 1}


def test_unknown_mode():
    with pytest.raises(ValueError):
        go("nope", raw_predictor)


def test_identical_handles_unhashable():
    assert identical([([1],)], [([1],)]) and not identical([(1,), (1,)], [(1,)])


def test_budget_stop_pauses_and_resume_continues():
    from data_agent.llm.budget import BudgetExceeded
    calls = {"n": 0}

    def pred(item, ex, rid):
        calls["n"] += 1
        if calls["n"] == 2:
            raise BudgetExceeded("budget: spent $0.30")
        return raw_predictor(item, ex, rid)
    store = MemoryStore()
    rid, m, _, _ = go("pipeline", pred, store=store, items=ITEMS[:3], usage=lambda: {"cost_usd": 0.3})
    assert m["paused"] == {"reason": "budget: spent $0.30", "done": 1, "total": 3}
    assert len(store.runs[rid]["items"]) == 1 and store.runs[rid]["usage"] == {"cost_usd": 0.3}
    _, m2, _, _ = go("pipeline", raw_predictor, store=store, items=ITEMS[:3], resume=rid)
    assert "paused" not in m2 and m2["n"] == 3


def test_quota_exhausted_pauses_instead_of_failing_items():
    from data_agent.llm.budget import QuotaExhausted

    def pred(item, ex, rid):
        raise QuotaExhausted("HTTP 429 after 4 attempts")
    store = MemoryStore()
    rid, m, _, _ = go("pipeline", pred, store=store, items=ITEMS[:3])
    assert m["paused"]["reason"].startswith("HTTP 429") and m["paused"]["done"] == 0
    assert store.runs[rid]["items"] == []


def test_peak_hours_pause_keeps_checkpoint():
    from data_agent.llm.budget import PeakHours
    calls = []

    def pred(item, ex, rid):
        calls.append(item.question_id)
        if len(calls) == 2:
            raise PeakHours("peak-hour window")
        return raw_predictor(item, ex, rid)
    store = MemoryStore()
    rid, m, _, _ = go("pipeline", pred, store=store, items=ITEMS[:3])
    assert m["paused"]["reason"] == "peak-hour window" and m["paused"]["done"] == 1
    assert [r["item_id"] for r in store.runs[rid]["items"]] == ["0"]


def test_resume_refuses_changed_settings():
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location("run_bird", pathlib.Path(__file__).parents[2] / "eval" / "run_bird.py")
    rb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rb)
    stored = {"llm_model": "deepseek-flash", "thinking": "high", "prompt_version": "bird-official-5b256b5a",
              "offpeak_only": True, "llm_client": "openai-compat", "official_prompt": {"x": 1}}
    assert rb.resume_mismatch(stored, dict(stored)) == {}
    assert rb.resume_mismatch(stored, {**stored, "prompt_version": "bird-gen-v1"}) == \
        {"prompt_version": ("bird-official-5b256b5a", "bird-gen-v1")}


def test_holdout_is_full_minus_smoke(monkeypatch):
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location("run_bird", pathlib.Path(__file__).parents[2] / "eval" / "run_bird.py")
    rb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rb)
    monkeypatch.setattr(rb, "read_ids", lambda: [1, 3])
    chosen, spec_ = rb.select(ITEMS, "holdout")
    assert [it.question_id for it in chosen] == [0, 2] and spec_["subset"] == "holdout"
    monkeypatch.setattr(rb, "read_ids", lambda: [1, 99])
    with pytest.raises(SystemExit):
        rb.select(ITEMS, "holdout")
