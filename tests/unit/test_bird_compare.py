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


# ---------------------------------------------------------------- same guard (stage 3)
import pytest  # noqa: E402

from data_agent.bird.compare import GUARD_FILES, GuardMismatch, same_guard, write_report  # noqa: E402


def blobs(table):
    return lambda commit, path: table.get((commit, path))


SAME = {(c, p): f"blob-{p}" for c in ("aaa1111", "bbb2222") for p in GUARD_FILES}


def test_same_guard_passes_and_returns_blobs():
    assert same_guard(("aaa1111", False), ("bbb2222", False), blob=blobs(SAME)) == {p: f"blob-{p}" for p in GUARD_FILES}


def test_different_guard_is_refused():
    t = dict(SAME)
    t[("bbb2222", "src/data_agent/sql/guard.py")] = "other"
    with pytest.raises(GuardMismatch, match="guard.py differs"):
        same_guard(("aaa1111", False), ("bbb2222", False), blob=blobs(t))


def test_different_bird_policy_is_refused():
    t = dict(SAME)
    t[("aaa1111", "src/data_agent/bird/policy.py")] = "other"
    with pytest.raises(GuardMismatch, match="policy.py differs"):
        same_guard(("aaa1111", False), ("bbb2222", False), blob=blobs(t))


@pytest.mark.parametrize("base,new,msg", [
    (("aaa1111", True), ("bbb2222", False), "dirty"),
    (("aaa1111", False), ("bbb2222", None), "dirty"),
    ((None, False), ("bbb2222", False), "no git commit"),
])
def test_unverifiable_runs_are_refused(base, new, msg):
    with pytest.raises(GuardMismatch, match=msg):
        same_guard(base, new, blob=blobs(SAME))


def test_unknown_commit_is_refused():
    with pytest.raises(GuardMismatch, match="not found"):
        same_guard(("zzz9999", False), ("bbb2222", False), blob=blobs(SAME))


def test_write_report_checks_guard_before_writing(tmp_path, monkeypatch):
    class Store:
        def git(self, rid):
            return {"b": ("aaa1111", False), "n": ("bbb2222", False)}[rid]

        def correct_map(self, rid):
            raise AssertionError("must not get this far")

    t = dict(SAME)
    t[("bbb2222", GUARD_FILES[0])] = "other"
    monkeypatch.setattr("data_agent.bird.compare.git_blob", blobs(t))
    monkeypatch.setattr("data_agent.bird.compare.same_guard.__defaults__", (blobs(t),))
    with pytest.raises(GuardMismatch):
        write_report(Store(), "b", "n", out_dir=tmp_path)
    assert not list(tmp_path.iterdir())


def test_git_blob_reads_the_repository():
    """The real git lookup: HEAD has both guard files; an unknown commit gives None."""
    from data_agent.bird.compare import git_blob
    head = __import__("subprocess").run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if not head:
        pytest.skip("not a git checkout")
    assert all(git_blob(head, p) for p in GUARD_FILES)
    assert git_blob("0" * 40, GUARD_FILES[0]) is None


def test_noise_baseline_counts_flips_per_pair():
    from data_agent.bird.compare import noise_baseline
    r1 = {"1": True, "2": False, "3": True}
    r2 = {"1": True, "2": True, "3": True}
    r3 = {"1": False, "2": False, "3": True}
    nb = noise_baseline({"A": [("x", r1), ("y", r2), ("z", r3)], "B": [("u", r1), ("v", r1)]})
    a = nb["configs"]["A"]
    assert a["correct"] == [2, 3, 1]
    assert [p["flips"] for p in a["pairs"]] == [1, 1, 2]       # x-y, x-z, y-z
    assert a["items_ever_flipped"] == ["1", "2"]
    assert nb["flips_per_pair"] == [1, 1, 2, 0]
    assert nb["summary"] == {"pairs": 4, "min": 0, "max": 2, "mean": 1.0}


def test_report_shows_noise_baseline(tmp_path, monkeypatch):
    import json as _json
    from data_agent.bird import compare
    (tmp_path / "m__off.json").write_text(_json.dumps({"flips_per_pair": [3, 5], "summary":
                                                       {"pairs": 2, "min": 3, "max": 5, "mean": 4.0}}))
    monkeypatch.setattr(compare, "NOISE_DIR", tmp_path)
    monkeypatch.setattr(compare.load_noise, "__defaults__", (tmp_path,))
    monkeypatch.setattr(compare.noise_path, "__defaults__", (tmp_path,))
    monkeypatch.setattr(compare.same_guard, "__defaults__", (blobs(SAME),))

    class Store:
        def git(self, rid):
            return {"b": ("aaa1111", False), "n": ("bbb2222", False)}[rid]

        def correct_map(self, rid):
            return {"b": {"1": True, "2": False}, "n": {"1": False, "2": True}}[rid]

        def config(self, rid):
            return {"llm_model": "m", "thinking": "off"}

        def label(self, rid):
            return rid

    path, r = compare.write_report(Store(), "b", "n", out_dir=tmp_path / "out")
    md = path.read_text(encoding="utf-8")
    assert "Noise baseline (m, thinking off" in md and "3, 5" in md and "2 discordant items are within" in md
    assert r["noise_baseline"]["summary"]["max"] == 5

    class OlistStore(Store):      # the BIRD noise baseline is not attached to an Olist golden comparison
        def kind(self, rid):
            return "olist_golden"

    _, r2 = compare.write_report(OlistStore(), "b", "n", out_dir=tmp_path / "out2")
    assert "noise_baseline" not in r2


def test_report_without_noise_baseline_has_no_section(tmp_path, monkeypatch):
    from data_agent.bird import compare
    monkeypatch.setattr(compare.load_noise, "__defaults__", (tmp_path,))
    monkeypatch.setattr(compare.same_guard, "__defaults__", (blobs(SAME),))

    class Store:
        def git(self, rid):
            return {"b": ("aaa1111", False), "n": ("bbb2222", False)}[rid]

        def correct_map(self, rid):
            return {"1": True}

        def config(self, rid):
            return {"llm_model": "other", "thinking": "low"}

        def label(self, rid):
            return rid

    path, r = compare.write_report(Store(), "b", "n", out_dir=tmp_path / "out")
    assert "Noise baseline" not in path.read_text(encoding="utf-8") and "noise_baseline" not in r


def test_report_lists_types_only_category(tmp_path, monkeypatch):
    from data_agent.bird import compare
    monkeypatch.setattr(compare.load_noise, "__defaults__", (tmp_path,))
    monkeypatch.setattr(compare.same_guard, "__defaults__", (blobs(SAME),))

    class Store:
        def git(self, rid):
            return {"b": ("aaa1111", False), "n": ("bbb2222", False)}[rid]

        def correct_map(self, rid):
            return {"1": False, "2": False, "3": True}

        def types_only(self, rid):
            return {"b": {"1"}, "n": {"1", "2"}}[rid]

        def label(self, rid):
            return rid

    path, r = compare.write_report(Store(), "b", "n", out_dir=tmp_path / "out")
    assert r["types_only"] == {"base": ["1"], "new": ["1", "2"], "added": ["2"], "removed": []}
    assert "New in this category with the new run: 2" in path.read_text(encoding="utf-8")
