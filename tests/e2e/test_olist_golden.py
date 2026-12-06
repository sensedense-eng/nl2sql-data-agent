"""Signed Olist golden questions with the real LLM (run with: pytest -m llm tests/e2e/test_olist_golden.py -s).

Records eval_run(kind='olist_golden'). No pass threshold: the test only checks that the run was recorded.
"""
from __future__ import annotations

import pytest

from data_agent.config import load_settings
from data_agent.evaluation.golden import load_items, render, run_golden
from data_agent.llm.client import OpenAICompatClient

pytestmark = [pytest.mark.llm, pytest.mark.integration]


def test_signed_golden_questions_recorded():
    s = load_settings()
    if not s.llm_provider or not s.has_llm(s.llm_provider):
        pytest.skip("LLM_PROVIDER or its key / model not set in .env")
    items, _ = load_items()
    if not items:
        pytest.skip("no signed golden questions yet (eval/olist_golden.yaml)")
    run = run_golden(s, OpenAICompatClient(s))
    render(run)
    assert run.metric["n"] == len(items)
