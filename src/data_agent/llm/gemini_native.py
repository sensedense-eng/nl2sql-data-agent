"""Gemini through the native generateContent API (stage 2, T8; decision log L32 / L34, S2-16).

The OpenAI-compatible endpoint does not report thinking tokens, which are billed at the output price.
The native response does: usageMetadata.{promptTokenCount, candidatesTokenCount, thoughtsTokenCount,
cachedContentTokenCount, totalTokenCount}. BIRD runs use this client so that every call is charged in
full. Same LLMClient interface and the same prompts; only the transport differs.

- thinking level: generationConfig.thinkingConfig.thinkingLevel (the same LLM_THINKING setting);
- thought parts (part.thought == true) are not part of the answer text;
- if totalTokenCount exceeds prompt + candidates + thoughts, the difference is added to the billed
  thinking tokens (conservative) and flagged in usage_note;
- 429 / 500 / 503: retried up to `retries` times, waiting the server's RetryInfo.retryDelay when given;
  a 429 that persists raises QuotaExhausted (the run pauses: it is not the item's failure), with the
  quota ids and limits from the QuotaFailure details;
- the API key goes in the x-goog-api-key header and is scrubbed from every error message.
Uses only the standard library (no new dependency).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from data_agent.config import Settings
from data_agent.llm.budget import QuotaExhausted
from data_agent.llm.client import LLMError, LLMResponse

RETRY_STATUS = {429, 500, 503}


def native_base(openai_base_url: str) -> str:
    """https://generativelanguage.googleapis.com/v1beta/openai/ -> .../v1beta"""
    base = openai_base_url.rstrip("/")
    return base[: -len("/openai")] if base.endswith("/openai") else base


def build_body(messages: list[dict[str, str]], thinking: str) -> dict[str, Any]:
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages if m["role"] != "system"]
    body: dict[str, Any] = {"contents": contents,
                            "generationConfig": {"thinkingConfig": {"thinkingLevel": thinking}}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return body


def parse_response(data: dict[str, Any], *, request_model: str, thinking: str, latency_ms: int) -> LLMResponse:
    cands = data.get("candidates") or []
    cand = cands[0] if cands else {}
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    thought_chars = sum(len(p.get("text", "")) for p in parts if p.get("thought"))
    u = data.get("usageMetadata") or {}
    prompt = u.get("promptTokenCount")
    out = u.get("candidatesTokenCount", 0 if prompt is not None else None)
    thoughts = u.get("thoughtsTokenCount", 0)
    total = u.get("totalTokenCount")
    if prompt is not None and total is not None and total > prompt + (out or 0) + thoughts:
        thoughts = total - prompt - (out or 0)       # bill anything unexplained as output
    return LLMResponse(
        text=text, request_model=request_model, response_model=data.get("modelVersion"), thinking=thinking,
        provider="gemini-native", prompt_tokens=prompt, completion_tokens=out, latency_ms=latency_ms,
        finish_reason=cand.get("finishReason"), reasoning_chars=thought_chars, reasoning_tokens=thoughts,
        cached_tokens=u.get("cachedContentTokenCount", 0))


def retry_delay_s(err_body: str, default: float) -> float:
    try:
        for d in json.loads(err_body).get("error", {}).get("details", []):
            m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    except (ValueError, AttributeError):
        pass
    return default


def quota_summary(err_body: str) -> str:
    """'quotaId (limit N)' for each violated quota, else the start of the message."""
    try:
        err = json.loads(err_body).get("error", {})
    except ValueError:
        return err_body[:300]
    ids = [v.get("quotaId", "?") for d in err.get("details", []) for v in d.get("violations", [])]
    limits = re.findall(r"limit: (\d+)", err.get("message", ""))
    if ids:
        return "; ".join(f"{q} (limit {limits[i]})" if i < len(limits) else q for i, q in enumerate(ids))
    return str(err.get("message", ""))[:300]


class GeminiNativeClient:
    def __init__(self, settings: Settings, *, timeout_s: float = 120.0, retries: int = 3,
                 max_wait_s: float = 90.0, sleep: Any = time.sleep, opener: Any = None, model: str | None = None):
        cfg = settings.llm("gemini")
        self._secret = cfg.api_key.get()
        self.provider = "gemini-native"
        self.model = model or cfg.model
        self.thinking = cfg.thinking
        self.temperature = None
        self.base_url = native_base(cfg.base_url)
        self._timeout, self._retries, self._max_wait = timeout_s, retries, max_wait_s
        self._sleep = sleep
        self._open = opener or urllib.request.urlopen

    def _scrub(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        url = f"{self.base_url}/models/{self.model.removeprefix('models/')}:generateContent"
        payload = json.dumps(build_body(messages, self.thinking)).encode("utf-8")
        for attempt in range(self._retries + 1):
            req = urllib.request.Request(url, data=payload, method="POST", headers={
                "Content-Type": "application/json", "x-goog-api-key": self._secret})
            t0 = time.perf_counter()
            try:
                with self._open(req, timeout=self._timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
                return parse_response(data, request_model=self.model, thinking=self.thinking,
                                      latency_ms=int((time.perf_counter() - t0) * 1000))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                if e.code in RETRY_STATUS and attempt < self._retries:
                    self._sleep(min(retry_delay_s(body, 2.0 * (attempt + 1)), self._max_wait))
                    continue
                if e.code == 429:
                    raise QuotaExhausted(self._scrub(f"HTTP 429 after {attempt + 1} attempts: "
                                                     f"{quota_summary(body)}")) from None
                raise LLMError(self._scrub(f"HTTP {e.code}: {body[:300]}")) from None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                if attempt < self._retries:
                    self._sleep(2.0 * (attempt + 1))
                    continue
                raise LLMError(self._scrub(f"{type(e).__name__}: {e}")) from None
        raise LLMError("unreachable")
