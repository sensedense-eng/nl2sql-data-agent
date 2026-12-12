"""OpenAICompatClient against a mocked HTTP transport (no network), for both providers."""
from __future__ import annotations

import json

import httpx2
import openai
import pytest

from data_agent.config import PROVIDERS, ConfigError, Secret, Settings
from data_agent.llm.client import FakeLLM, LLMError, OpenAICompatClient, thinking_options

KEY = "sk-" + "unit0test0key0do0not0leak0"


def settings(provider="deepseek", thinking=None, model="model-from-env"):
    return Settings(llm_provider=provider, llm_thinking=thinking or PROVIDERS[provider].default_thinking,
                    api_keys={provider: Secret(KEY)},
                    base_urls={n: "https://api.example.test/v1/" for n in PROVIDERS},
                    models={provider: model}, pg_host="x", pg_port=1, passwords={})


def client_with(handler, **kw):
    http = openai.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    return OpenAICompatClient(settings(**kw), http_client=http, timeout_s=5)


def ok_body(model="served-model-v9", reasoning_tokens=None):
    usage = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    return {"id": "x", "object": "chat.completion", "created": 0, "model": model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "```sql\nSELECT 1\n```"}}],
            "usage": usage}


def capture(reasoning_tokens=None, **kw):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx2.Response(200, json=ok_body(reasoning_tokens=reasoning_tokens))

    r = client_with(handler, **kw).complete([{"role": "user", "content": "hi"}])
    return seen, r


def test_deepseek_default_disables_thinking():
    seen, r = capture(provider="deepseek")
    assert seen["body"]["model"] == "model-from-env"
    assert seen["body"]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in seen["body"]
    assert seen["body"]["temperature"] == 0.0       # DeepSeek: temperature 0 is sent
    assert seen["url"] == "https://api.example.test/v1/chat/completions"
    assert r.text.startswith("```sql") and r.request_model == "model-from-env"
    assert r.response_model == "served-model-v9"          # recorded as reported by the API
    assert (r.prompt_tokens, r.completion_tokens) == (11, 7)
    assert (r.provider, r.thinking, r.reasoning_chars, r.reasoning_tokens) == ("deepseek", "off", 0, None)


def test_deepseek_thinking_level_sends_both_fields():
    seen, r = capture(provider="deepseek", thinking="high")
    assert seen["body"]["thinking"] == {"type": "enabled"} and seen["body"]["reasoning_effort"] == "high"
    assert r.thinking == "high"


def test_gemini_default_is_lowest_effort_and_no_thinking_config():
    seen, r = capture(provider="gemini", reasoning_tokens=42)
    assert seen["body"]["reasoning_effort"] == "low"
    assert "thinking" not in seen["body"] and "extra_body" not in seen["body"]
    assert "google" not in seen["body"]           # reasoning_effort and thinking_config cannot be combined
    assert "temperature" not in seen["body"] and "top_p" not in seen["body"]   # Gemini docs: remove them (L33)
    assert (r.provider, r.thinking, r.reasoning_tokens) == ("gemini", "low", 42)


def test_one_client_class_for_both_providers():
    assert thinking_options("gemini", "medium") == {"reasoning_effort": "medium"}
    assert thinking_options("deepseek", "off") == {"extra_body": {"thinking": {"type": "disabled"}}}
    with pytest.raises(ValueError):
        thinking_options("other", "low")


def test_reasoning_content_length_recorded():
    def handler(request):
        body = ok_body()
        body["choices"][0]["message"]["reasoning_content"] = "step by step"
        return httpx2.Response(200, json=body)

    r = client_with(handler, thinking="low").complete([{"role": "user", "content": "hi"}])
    assert r.reasoning_chars == 12


def test_list_models():
    def handler(request):
        assert request.url.path.endswith("/models")
        return httpx2.Response(200, json={"object": "list", "data": [
            {"id": "m-b", "object": "model", "created": 0, "owned_by": "x"},
            {"id": "m-a", "object": "model", "created": 0, "owned_by": "x"}]})

    assert client_with(handler, provider="gemini").list_models() == ["m-a", "m-b"]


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


@pytest.mark.parametrize("provider,model_key", [("deepseek", "DEEPSEEK_MODEL"), ("gemini", "GEMINI_MODEL")])
def test_missing_model_is_config_error(provider, model_key):
    with pytest.raises(ConfigError, match=model_key):
        OpenAICompatClient(settings(provider=provider, model=None))


def test_fake_llm_scripted_and_exhaustion(tmp_path):
    p = tmp_path / "fake.yaml"
    p.write_text("replies:\n  - 'SELECT 1'\n", encoding="utf-8")
    fake = FakeLLM.from_yaml(p)
    assert fake.complete([{"role": "user", "content": "q"}]).text == "SELECT 1"
    with pytest.raises(LLMError, match="ran out"):
        fake.complete([{"role": "user", "content": "q"}])
    assert len(fake.calls) == 2


def test_deepseek_usage_cache_hits_and_reasoning_convention():
    body = ok_body(reasoning_tokens=5)
    body["usage"].update({"prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 7,
                          "prompt_tokens_details": {"cached_tokens": 4}})

    r = client_with(lambda request: httpx2.Response(200, json=body), thinking="high").complete(
        [{"role": "user", "content": "hi"}])
    assert (r.prompt_tokens, r.completion_tokens, r.reasoning_tokens, r.cached_tokens) == (11, 7, 5, 4)
    assert r.output_includes_reasoning      # completion_tokens 7 already contains the 5 reasoning tokens


@pytest.mark.parametrize("status,msg", [(402, "Insufficient Balance"), (429, "Rate Limit Reached")])
def test_balance_or_quota_pauses_the_run(status, msg):
    from data_agent.llm.client import QuotaExhausted

    def handler(request):
        return httpx2.Response(status, json={"error": {"message": f"{msg} {KEY}"}})

    with pytest.raises(QuotaExhausted) as e:
        client_with(handler).complete([{"role": "user", "content": "hi"}])
    assert str(status) in str(e.value) and KEY not in str(e.value)


def test_max_tokens_is_sent_and_errors_say_whether_the_call_may_have_been_charged():
    """Service budget (S4-20): only a call that may have reached the provider keeps its reservation."""
    seen = []
    outcomes = [httpx2.Response(200, json=ok_body()), httpx2.Response(500, json={}), httpx2.Response(400, json={}),
                httpx2.ReadTimeout("slow"), httpx2.ConnectError("refused")]

    def handler(request):
        seen.append(json.loads(request.read()))
        o = outcomes[len(seen) - 1]
        if isinstance(o, Exception):
            raise o
        return o

    http = openai.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    c = OpenAICompatClient(settings(), http_client=http, timeout_s=5, max_retries=0, max_output_tokens=77)
    msg = [{"role": "user", "content": "hi"}]
    c.complete(msg)
    assert seen[0]["max_tokens"] == 77
    for retryable, maybe_billed in ((True, False), (False, False), (True, True), (True, False)):
        with pytest.raises(LLMError) as e:
            c.complete(msg)
        assert (e.value.retryable, e.value.maybe_billed) == (retryable, maybe_billed)
    assert len(seen) == 5


def test_max_tokens_is_not_sent_by_default():
    assert "max_tokens" not in capture()[0]["body"]      # evaluation requests are unchanged
