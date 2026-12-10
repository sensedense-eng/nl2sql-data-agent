"""Column value hints (configuration A+V): matching, prompt-block limits, index file checks, build-account
checks. Synthetic data only: no BIRD or Olist values (design D19, value_hints_design section 4)."""
from __future__ import annotations

import re
from importlib import resources

import pytest

from data_agent.sql import generator
from data_agent.values import build as vbuild
from data_agent.values.index import (BLOCK_HEADER, FORMAT, PARAMS, ColumnValues, ValueHints, ValueIndex,
                                     ValueIndexError, candidates, fold, keys, load_index, similarity,
                                     sql_literal, write_index)


def index(*cols: tuple[str, str, dict[str, int]], **header) -> ValueIndex:
    h = {"format": FORMAT, "db": "shop", "data_sha256": "d" * 64, "session_user": "reader",
         "include_rls_tables": False, "max_avg_bytes": PARAMS["max_avg_bytes"], "tables": [], **header}
    return ValueIndex(h, [ColumnValues(t, c, list(v), list(v.values())) for t, c, v in cols])


def hint(ix: ValueIndex, q: str, evidence: str = "", **params):
    return ValueHints(ix, params={**PARAMS, **params}).hint(q, evidence)


CITY = ("customer", "city", {"Lyon, France": 130, "France": 206, "Paris": 50, "Nice": 3})
CODE = ("site", "code", {"0123": 1, "0456": 2})
TAGS = ("visit", "tags", {"A, B": 4, "B": 9, "C, A": 1})


# ------------------------------------------------------------------------------------------ normalisation
def test_fold_casefolds_strips_accents_and_collapses_space():
    assert fold("  São   PAULO ") == "sao paulo"
    assert keys("Lyon, France") == ("lyon", "france")


def test_numbers_compare_without_leading_zeros():
    assert keys("0123") == keys("123") == ("#123",)
    assert keys("0") == ("#0",)


def test_sql_literal_escapes_and_truncates():
    assert sql_literal("O'Brien", 60) == "'O''Brien'"
    assert sql_literal("x" * 70, 60) == "'" + "x" * 60 + "' (truncated)"


def test_similarity_is_trigram_based():
    assert similarity("lisbon", "lisbon") == 1.0
    assert similarity("lisbonn", "lisbon") >= 0.6
    assert similarity("paris", "tokyo") == 0.0


# ------------------------------------------------------------------------------------------ candidates
def test_candidates_quoted_ngrams_and_stopwords():
    c = {x.text for x in candidates("How many customers live in 'Lyon' or in the north of France?")}
    assert "lyon" in c and "france" in c and "customers live" in c
    assert not {"how", "the", "in", "of", "or"} & c                 # stopwords never stand alone
    assert not any(t.startswith("the ") or t.endswith(" of") for t in c)  # nor at either end


def test_candidates_short_words_and_numbers():
    c = {x.text for x in candidates("id 42 at site 0123 and ab")}
    assert "42" not in c and "ab" not in c                       # under the length limits
    assert "0123" in c


def test_candidates_from_cjk_text_use_latin_runs_only():
    c = {x.text for x in candidates("sao paulo 的客户有多少")}
    assert "sao paulo" in c
    assert all(re.fullmatch(r"[a-z0-9 ]+", t) for t in c)


# ------------------------------------------------------------------------------------------ matching tiers
def test_exact_beats_contains():
    h = hint(index(CITY), "customers from France")
    col = h.columns[0]
    assert col["values"][0] == {"value": "France", "rows": 206, "tier": 1, "candidate": "france"}
    assert col["values"][1]["value"] == "Lyon, France" and col["values"][1]["tier"] == 2


def test_city_country_form_is_found_by_contains():
    h = hint(index(CITY), "people in France")
    assert "'Lyon, France' (130 rows)" in h.block


def test_multi_value_column():
    h = hint(index(TAGS), "visits tagged with A")   # one-letter words are not candidates
    assert h.block == ""
    h = hint(index(TAGS), "visits tagged 'A'")      # a quoted value is
    vals = {v["value"] for v in h.columns[0]["values"]}
    assert vals == {"A, B", "C, A"}


def test_leading_zero():
    h = hint(index(CODE), "the site with code 1234 or code 123", min_number_digits=3)
    assert "'0123' (1 row)" in h.block and '[question has "123"]' in h.block


def test_fuzzy_only_when_nothing_else_matched():
    ix = index(("city", "name", {"Lisbon": 5, "Lisboa Norte": 2}))
    h = hint(ix, "orders shipped to Lisbonn", fuzzy=True, fuzzy_threshold=0.6)
    assert h.columns and h.columns[0]["tier"] == 3 and h.columns[0]["values"][0]["value"] == "Lisbon"
    h = hint(ix, "orders shipped to Lisbon", fuzzy=True, fuzzy_threshold=0.6)
    assert h.columns[0]["tier"] == 1 and all(v["tier"] == 1 for v in h.columns[0]["values"])


def test_fuzzy_is_off_by_default():
    """Decision S3-5: tier 3 is off. Even when on, the design's 0.8 misses a one-letter typo in a
    6-letter word (pg_trgm-style similarity about 0.67)."""
    assert PARAMS["fuzzy"] is False
    ix = index(("city", "name", {"Lisbon": 5}))
    assert hint(ix, "orders to Lisbonn", fuzzy=True, fuzzy_threshold=0.6).block != ""
    assert hint(ix, "orders to Lisbonn").block == ""
    assert 0.6 < similarity("lisbonn", "lisbon") < PARAMS["fuzzy_threshold"]


def test_fuzzy_needs_min_length():
    ix = index(("city", "name", {"Nice": 5}))
    assert hint(ix, "orders to Nica").block == ""


def test_low_coverage_contains_hits_are_dropped():
    ix = index(("school", "name", {"North Valley High School of Arts and Sciences": 1, "Arts": 2}))
    h = hint(ix, "schools teaching arts")
    assert [v["value"] for v in h.columns[0]["values"]] == ["Arts"]


def test_common_word_reports_count_per_candidate():
    ix = index(("place", "loc", {f"Town{i}, Ruritania": 100 - i for i in range(60)} | {"Ruritania": 500}))
    h = hint(ix, "users located in Ruritania")
    line = h.block.splitlines()[1]
    assert line.startswith("- place.loc: 'Ruritania' (500 rows), 'Town0, Ruritania' (100 rows)")
    assert line.endswith('; values matching "ruritania": 61')


# ------------------------------------------------------------------------------------------ discrimination
def test_partial_hits_of_a_widespread_word_are_dropped_but_exact_kept():
    cols = [(f"t{i}", "c", {f"Big {i}": 5, f"Big {i} two": 1}) for i in range(4)] + [("u", "c", {"Big": 2})]
    h = hint(index(*cols), "how big")
    assert h.dropped == {"big": "4 columns"}
    assert [(c["table"], [v["value"] for v in c["values"]]) for c in h.columns] == [("u", ["Big"])]
    h = hint(index(*cols), "how big", max_candidate_columns=None)
    assert len(h.columns) == 5


def test_word_in_up_to_three_columns_is_kept():
    cols = [(f"t{i}", "c", {f"Big {i}": 5}) for i in range(3)]
    assert len(hint(index(*cols), "how big").columns) == 3


def test_value_share_rule_is_off_by_default_and_works_when_set():
    ix = index(("v", "tags", {"A1, B2": 4, "A1": 9, "C3, A1": 1, "D4": 1}))
    assert PARAMS["max_value_share"] is None
    assert len(hint(ix, "tag 'A1'").columns[0]["values"]) == 3            # multi-value forms shown
    h = hint(ix, "tag 'A1'", max_value_share=0.3)
    assert [v["value"] for v in h.columns[0]["values"]] == ["A1"] and "a1" in h.dropped


def test_dropped_candidates_are_traced():
    cols = [(f"t{i}", "c", {f"Big {i}": 5}) for i in range(5)]
    assert hint(index(*cols), "how big").trace()["dropped_candidates"] == {"big": "5 columns"}


def test_leading_zero_ranks_as_exact():
    """A code written without its leading zero is an exact hit (not pushed below other exact hits) and the
    line notes the question's form."""
    ix = index(("site", "label", {"Closed": 50}), ("site", "code", {"0987654321": 1}))
    h = hint(ix, "closed sites and site 987654321")
    lines = h.block.splitlines()[1:]
    assert lines[0] == "- site.code: '0987654321' (1 row) [question has \"987654321\"]"
    assert h.columns[0]["tier"] == 1


# ------------------------------------------------------------------------------------------ block limits
def test_no_match_omits_block():
    assert hint(index(CITY), "total revenue last year").block == ""


def test_values_per_column_and_columns_cap():
    cols = [(f"t{i}", "c", {f"Zed {j}": j + 1 for j in range(5)} | {"Zed": 9}) for i in range(12)]
    h = hint(index(*cols), "rows about zed")
    lines = h.block.splitlines()[1:]
    assert len(lines) == PARAMS["max_columns"]
    assert all(line.count(" row") <= PARAMS["values_per_column"] for line in lines)
    assert sum(c["shown"] for c in h.columns) == PARAMS["max_columns"] and len(h.columns) == 12


def test_block_char_cap():
    cols = [(f"table_{i}", "column_name", {("Qux " + "w" * 55): 1, ("Qux " + "v" * 55): 2, "Qux": 3})
            for i in range(8)]
    h = hint(index(*cols), "about qux", block_chars=600, max_candidate_columns=None)
    assert 0 < len(h.block) <= 600
    assert sum(c["shown"] for c in h.columns) < 8


def test_value_quotes_are_escaped_in_block():
    h = hint(index(("person", "name", {"O'Brien": 2})), "orders by O'Brien")
    assert "'O''Brien' (2 rows)" in h.block


def test_block_header_and_names_quoted():
    h = hint(index(("Shop Items", "Item Name", {"Widget": 1})), "how many widget")
    assert h.block.startswith(BLOCK_HEADER + "\n")
    assert '- "Shop Items"."Item Name": \'Widget\' (1 row)' in h.block


def test_custom_quoter_is_used():
    ix = index(("t", "c", {"Widget": 1}))
    h = ValueHints(ix, quote=lambda t, c: f"<{c or t}>").hint("widget count")
    assert "- <t>.<c>: 'Widget'" in h.block


def test_trace_lists_unshown_columns_too():
    cols = [(f"t{i}", "c", {"Zed": 1}) for i in range(10)]
    tr = hint(index(*cols), "zed").trace()
    assert tr["n_columns_matched"] == 10 and tr["n_columns_shown"] == 8
    assert {"table", "column", "tier", "values", "shown", "candidates"} <= set(tr["columns"][0])


# ------------------------------------------------------------------------------------------ prompt
def test_prompt_unchanged_without_hints_and_block_before_question():
    for ps in (generator.BIRD, generator.OLIST):
        base = generator.build_messages("Q?", "SCHEMA", evidence="E", prompts=ps)
        same = generator.build_messages("Q?", "SCHEMA", evidence="E", hints="", prompts=ps)
        assert base == same
        with_h = generator.build_messages("Q?", "SCHEMA", evidence="E", hints="HINTS", prompts=ps)[1]["content"]
        assert with_h.index("SCHEMA>>>") < with_h.index("HINTS") < with_h.index("Q?")
        assert with_h.replace("HINTS\n\n", "") == base[1]["content"]


def test_hints_with_dollar_signs_are_not_expanded():
    m = generator.build_messages("Q?", "S", hints="- t.c: '$question' (1 row)", prompts=generator.BIRD)
    assert "'$question' (1 row)" in m[1]["content"]


def test_builder_prompt_sets_refuse_hints():
    ps = generator.PromptSet("x", "", "", builder=lambda q, s, e: [{"role": "user", "content": q}])
    with pytest.raises(ValueError):
        generator.build_messages("Q", "S", hints="H", prompts=ps)


def test_templates_and_code_hold_no_concrete_values():
    """D19: nothing value-specific in the prompt templates or the hint code."""
    texts = [resources.files("data_agent.llm.prompts").joinpath(n).read_text(encoding="utf-8")
             for n in ("bird_generate_sql_user.txt", "bird_generate_sql_system.txt",
                       "generate_sql_user.txt", "generate_sql_system.txt")]
    texts.append(resources.files("data_agent.values").joinpath("index.py").read_text(encoding="utf-8"))
    for t in texts:
        for word in ("India", "SLE", "cdscode", "california", "Bangalore", "sao paulo"):
            assert word.lower() not in t.lower(), word


# ------------------------------------------------------------------------------------------ index file
def test_index_round_trip_and_header_checks(tmp_path):
    ix = index(CITY)
    p = tmp_path / "shop.json.gz"
    sha = write_index(ix.to_doc(), p)
    assert write_index(ix.to_doc(), tmp_path / "again.json.gz") == sha        # deterministic bytes
    loaded = load_index(p, db="shop", data_sha256="d" * 64, accounts={"reader"})
    assert loaded.header["file_sha256"] == sha and loaded.columns[0].values == ix.columns[0].values
    for kw, msg in [({"db": "other"}, "db"), ({"data_sha256": "e" * 64}, "data_sha256"),
                    ({"accounts": {"someone"}}, "built by")]:
        args = {"db": "shop", "data_sha256": "d" * 64, "accounts": {"reader"}, **kw}
        with pytest.raises(ValueIndexError, match=msg):
            load_index(p, **args)


def test_test_only_rls_index_is_refused(tmp_path):
    p = tmp_path / "x.json.gz"
    write_index(index(CITY, include_rls_tables=True).to_doc(), p)
    with pytest.raises(ValueIndexError, match="RLS"):
        load_index(p, db="shop", data_sha256="d" * 64, accounts={"reader"})


def test_missing_index_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_index(tmp_path / "none.json.gz", db="shop", data_sha256="d", accounts={"reader"})


# ------------------------------------------------------------------------------------------ build checks
class FakeConn:
    """Answers the two queries check_account makes."""

    def __init__(self, role_row, owned=()):
        self.role_row, self.owned = role_row, list(owned)

    def execute(self, q, params=None):
        rows = [self.role_row] if "rolsuper" in q else [(t,) for t in self.owned]
        return type("R", (), {"fetchone": lambda s: rows[0], "fetchall": lambda s: rows})()


@pytest.mark.parametrize("row,owned,msg", [
    (("postgres", "postgres", True, False), (), "superuser"),
    (("admin", "admin", False, True), (), "BYPASSRLS"),
    (("owner", "owner", False, False), ("customers",), "owns"),
    (("agent", "owner", False, False), (), "SET ROLE"),
])
def test_unsafe_build_accounts_are_refused(row, owned, msg):
    with pytest.raises(vbuild.UnsafeAccount, match=msg):
        vbuild.check_account(FakeConn(row, owned), "shop")


def test_ordinary_account_is_accepted():
    assert vbuild.check_account(FakeConn(("agent_x", "agent_x", False, False)), "shop") == "agent_x"
