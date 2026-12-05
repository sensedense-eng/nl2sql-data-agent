"""DeepSeekClient against a mocked HTTP transport (no network)."""
from __future__ import annotations

import json

import httpx2
import openai
import pytest

from data_agent.config import Secret, Settings
from data_agent.llm.client import DeepSeekClient, FakeLLM, LLMError, thinking_options

KEY = "sk-" + "unit0test0key0do0not0leak0"


def settings(thinking=False, model="model-from-env"):
    return Settings(deepseek_api_key=Secret(KEY), deepseek_base_url="https://api.example.test",
                    deepseek_model=model, deepseek_thinking=thinking, pg_host="x", pg_port=1,
                    passwords={})


def client_with(handler, **kw):
    http = openai.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    return DeepSeekClient(settings(**kw), http_client=http, timeout_s=5)


def ok_body(model="served-model-v9"):
    return {"id": "x", "object": "chat.completion", "created": 0, "model": model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "```sql\nSELECT 1\n```"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}}


def test_request_uses_env_model_and_disables_thinking():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx2.Response(200, json=ok_body())

    r = client_with(handler).complete([{"role": "user", "content": "hi"}])
    assert seen["body"]["model"] == "model-from-env"
    assert seen["body"]["thinking"] == {"type": "disabled"}
    assert seen["body"]["temperature"] == 0.0
    assert r.text.startswith("```sql") and r.request_model == "model-from-env"
    assert r.response_model == "served-model-v9"          # recorded as reported by the API
    assert (r.prompt_tokens, r.completion_tokens) == (11, 7) and r.thinking is False
    assert r.reasoning_chars == 0


def test_reasoning_content_length_recorded():
    def handler(request):
        body = ok_body()
        body["choices"][0]["message"]["reasoning_content"] = "step by step"
        return httpx2.Response(200, json=body)

    assert client_with(handler, thinking=True).complete([{"role": "user", "content": "hi"}]).reasoning_chars == 12


def test_thinking_on_is_explicit():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=ok_body())

    client_with(handler, thinking=True).complete([{"role": "user", "content": "hi"}])
    assert seen["body"]["thinking"] == {"type": "enabled"}
    assert thinking_options(False) == {"thinking": {"type": "disabled"}}


def test_retries_once_then_fails_without_leaking_key():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx2.Response(500, json={"error": {"message": f"boom {KEY}"}})

    with pytest.raises(LLMError) as e:
        client_with(handler).complete([{"role": "user", "content": "hi"}])
    assert len(calls) == 2                      # 1 try + 1 retry
    assert KEY not in str(e.value)


def test_auth_error_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx2.Response(401, json={"error": {"message": "bad key"}})

    with pytest.raises(LLMError):
        client_with(handler).complete([{"role": "user", "content": "hi"}])
    assert len(calls) == 1


def test_missing_model_is_config_error():
    from data_agent.config import ConfigError
    with pytest.raises(ConfigError, match="DEEPSEEK_MODEL"):
        DeepSeekClient(settings(model=None))


def test_fake_llm_scripted_and_exhaustion(tmp_path):
    p = tmp_path / "fake.yaml"
    p.write_text("replies:\n  - 'SELECT 1'\n", encoding="utf-8")
    fake = FakeLLM.from_yaml(p)
    assert fake.complete([{"role": "user", "content": "q"}]).text == "SELECT 1"
    with pytest.raises(LLMError, match="ran out"):
        fake.complete([{"role": "user", "content": "q"}])
    assert len(fake.calls) == 2
