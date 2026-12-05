"""One real call per provider through the pipeline (run with: pytest -m llm tests/e2e/test_llm_smoke.py -s).

A provider whose key or model is not in .env is skipped. Checks the request model and thinking level come
from .env, the API reports the model it served, SQL comes back and tokens are recorded in the trace.
Prints the served model name and the thinking-related token count (if the provider reports one).
"""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import PROVIDERS, load_settings
from data_agent.llm.client import OpenAICompatClient
from data_agent.trace.recorder import TraceRecorder

pytestmark = [pytest.mark.llm, pytest.mark.integration]


@pytest.mark.parametrize("provider", list(PROVIDERS))
def test_one_question_end_to_end(provider):
    settings = load_settings()
    if not settings.has_llm(provider):
        spec = PROVIDERS[provider]
        pytest.skip(f"{spec.key_env} / {spec.model_env} not set in .env")
    llm = OpenAICompatClient(settings, provider=provider)
    with Pipeline(settings, load_catalog(settings, "hq"), llm=llm, recorder=TraceRecorder(settings),
                  source="test") as p:
        r = p.ask("一共有多少个订单？", "hq")
    assert r.generated_sql and r.status == "ok", (r.status, r.error_code, r.message)
    assert r.prompt_tokens and r.completion_tokens
    assert r.llm_model and r.llm_provider == provider  # model as reported by the API
    with connect("meta_rw", dbname="agent_meta") as conn:
        out = conn.execute("SELECT output FROM meta.trace_step WHERE run_id = %s AND step_type = 'generate'",
                           (r.run_id,)).fetchone()[0]
    assert out["provider"] == provider
    assert out["request_model"] == settings.models[provider]
    assert out["thinking"] == llm.thinking
    if llm.thinking == "off":
        assert out["reasoning_chars"] == 0
    print(f"\nprovider={provider} request_model={out['request_model']} response_model={out['response_model']} "
          f"thinking={out['thinking']} reasoning_tokens={out['reasoning_tokens']} "
          f"reasoning_chars={out['reasoning_chars']} tokens={r.prompt_tokens}+{r.completion_tokens} "
          f"sql={r.executed_sql!r}")
