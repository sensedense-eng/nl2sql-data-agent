"""One real DeepSeek call through the pipeline (run with: pytest -m llm tests/e2e/test_deepseek_smoke.py).

Checks the request model comes from .env, the API reports the model it served, thinking is off (no
reasoning_content), SQL comes back and tokens are recorded in the trace.
"""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings
from data_agent.llm.client import DeepSeekClient
from data_agent.trace.recorder import TraceRecorder

pytestmark = [pytest.mark.llm, pytest.mark.integration]


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.deepseek_api_key or not s.deepseek_model:
        pytest.skip("DEEPSEEK_API_KEY / DEEPSEEK_MODEL not set in .env")
    return s


def test_one_question_end_to_end(settings):
    llm = DeepSeekClient(settings)
    with Pipeline(settings, load_catalog(settings, "hq"), llm=llm, recorder=TraceRecorder(settings),
                  source="test") as p:
        r = p.ask("一共有多少个订单？", "hq")
    assert r.generated_sql and r.status == "ok", (r.status, r.error_code, r.message)
    assert r.prompt_tokens and r.completion_tokens
    assert r.llm_model  # as reported by the API
    with connect("meta_rw", dbname="agent_meta") as conn:
        out = conn.execute("SELECT output FROM meta.trace_step WHERE run_id = %s AND step_type = 'generate'",
                           (r.run_id,)).fetchone()[0]
    assert out["request_model"] == settings.deepseek_model
    assert out["thinking"] is settings.deepseek_thinking
    if not settings.deepseek_thinking:
        assert out["reasoning_chars"] == 0
    print(f"\nrequest_model={out['request_model']} response_model={out['response_model']} "
          f"tokens={r.prompt_tokens}+{r.completion_tokens} sql={r.executed_sql!r}")
