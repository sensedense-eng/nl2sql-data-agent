"""Paired comparison (McNemar exact) and Wilson interval."""
from __future__ import annotations

import pytest

from data_agent.bird.compare import mcnemar_exact, paired, render, wilson


def test_mcnemar_exact_known_values():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(5, 5) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(2 / 32)          # 0.0625
    assert mcnemar_exact(1, 9) == pytest.approx(2 * 11 / 1024)   # 0.0215
    assert mcnemar_exact(9, 1) == mcnemar_exact(1, 9)


def test_wilson():
    lo, hi = wilson(39, 50)
    assert lo == pytest.approx(0.6476, abs=1e-3) and hi == pytest.approx(0.8725, abs=1e-3)   # by hand: 0.7600 -+ 0.1124
    assert wilson(0, 0) == (0.0, 0.0)


def test_paired():
    base = {"1": True, "2": False, "3": True, "4": False, "5": True}
    new = {"1": True, "2": True, "3": False, "4": False, "6": True}
    r = paired(base, new)
    assert r["n_common"] == 4 and r["new_right_base_wrong"] == ["2"] and r["new_wrong_base_right"] == ["3"]
    assert r["both_right"] == 1 and r["both_wrong"] == ["4"] and r["mcnemar_exact_p"] == 1.0
    assert r["only_in_base"] == ["5"] and r["only_in_new"] == ["6"]
    md = render(r, "A", "B")
    assert "new right, base wrong: 1** — 2" in md and "McNemar exact p = 1.0" in md
