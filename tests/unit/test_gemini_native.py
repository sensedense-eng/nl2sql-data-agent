"""Native Gemini client (T8): request shape, usage incl. thoughtsTokenCount, thought parts dropped,
retries on 429 with the server's retryDelay, key scrubbed. No network."""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from data_agent.config import LLMConfig, Secret
from data_agent.llm.client import LLMError
from data_agent.llm.gemini_native import GeminiNativeClient, build_body, native_base, parse_response


def test_native_base():
    assert native_base("https://generativelanguage.googleapis.com/v1beta/openai/") == \
        "https://generativelanguage.googleapis.com/v1beta"


def test_body():
    b = build_body([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], "low")
    assert b == {"contents": [{"role": "user", "parts": [{"text": "U"}]}],
                 "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}},
                 "systemInstruction": {"parts": [{"text": "S"}]}}


DATA = {"candidates": [{"content": {"parts": [{"text": "plan...", "thought": True}, {"text": "```sql\nSELECT 1\n```"}]},
                        "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 54, "candidatesTokenCount": 25, "thoughtsTokenCount": 120,
                          "totalTokenCount": 199, "cachedContentTokenCount": 10},
        "modelVersion": "gemini-4-hydrogen"}


def test_parse_usage_and_text():
    r = parse_response(DATA, request_model="gemini-4-hydrogen", thinking="low", latency_ms=5)
    assert r.text == "```sql\nSELECT 1\n```" and r.reasoning_chars == 7
    assert (r.prompt_tokens, r.completion_tokens, r.reasoning_tokens, r.cached_tokens) == (54, 25, 120, 10)
    assert r.finish_reason == "STOP" and r.response_model == "gemini-4-hydrogen"


def test_unexplained_total_billed_as_output():
    d = json.loads(json.dumps(DATA))
    d["usageMetadata"]["totalTokenCount"] = 209
    assert parse_response(d, request_model="m", thinking="low", latency_ms=0).reasoning_tokens == 130


class FakeHTTP:
    def __init__(self, outcomes):
        self.outcomes, self.requests = list(outcomes), []

    def __call__(self, req, timeout):
        self.requests.append(req)
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return io.BytesIO(json.dumps(o).encode())


def http_error(code, body):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(body).encode()))


FAKE_KEY = "test-not-a-real-key-123"


class StubSettings:
    """Never the real .env: a failing assertion must not be able to print a real key."""

    def llm(self, provider=None):
        return LLMConfig("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", Secret(FAKE_KEY),
                         "gemini-4-hydrogen", "low", None)


@pytest.fixture
def settings():
    return StubSettings()


def test_retry_on_429_uses_retry_delay(settings):
    waits = []
    busy = {"error": {"code": 429, "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                                 "retryDelay": "17s"}]}}
    http = FakeHTTP([http_error(429, busy), DATA])
    c = GeminiNativeClient(settings, opener=http, sleep=waits.append, model="gemini-4-hydrogen")
    r = c.complete([{"role": "user", "content": "q"}])
    assert waits == [17.0] and r.reasoning_tokens == 120 and len(http.requests) == 2
    req = http.requests[0]
    assert req.full_url.endswith("/v1beta/models/gemini-4-hydrogen:generateContent")
    assert req.get_header("X-goog-api-key") and "key=" not in req.full_url


def test_error_message_scrubs_key(settings):
    http = FakeHTTP([http_error(400, {"error": {"message": f"bad key {FAKE_KEY}"}})])
    c = GeminiNativeClient(settings, opener=http, sleep=lambda s: None)
    with pytest.raises(LLMError) as e:
        c.complete([{"role": "user", "content": "q"}])
    assert FAKE_KEY not in str(e.value) and "***" in str(e.value)


def test_persistent_429_pauses_the_run(settings):
    from data_agent.llm.budget import QuotaExhausted
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                      "message": "* Quota exceeded for metric: x, limit: 0, model: m",
                      "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                   "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-PaidTier3"}]},
                                  {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "46s"}]}}
    waits = []
    http = FakeHTTP([http_error(429, body) for _ in range(4)])
    c = GeminiNativeClient(settings, opener=http, sleep=waits.append, retries=3)
    with pytest.raises(QuotaExhausted, match=r"PaidTier3 \(limit 0\)"):
        c.complete([{"role": "user", "content": "q"}])
    assert waits == [46.0, 46.0, 46.0] and len(http.requests) == 4
