"""LLM access: one client for every OpenAI-compatible provider (Gemini, DeepSeek), plus a scripted fake.

- Provider, base URL, key and model come from settings (LLM_PROVIDER, <PROVIDER>_*); nothing hard-coded.
- The thinking level (LLM_THINKING) is sent explicitly on every request, because both providers
  default to thinking on. Request shape per provider: see thinking_options() (decision log L28).
- The model name the API reports back is recorded, since an id can be remapped server-side.
- Error messages are scrubbed of the API key.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

from data_agent.config import Settings


class LLMError(Exception):
    """LLM call failed. The message never contains the API key.

    retryable: connection error, timeout, 5xx. maybe_billed: no answer came back after the request may have been
    sent, so the provider may have charged for it (an HTTP error status or a refused connection is not charged)."""

    def __init__(self, *args: object, retryable: bool = False, maybe_billed: bool = False):
        super().__init__(*args)
        self.retryable, self.maybe_billed = retryable, maybe_billed


class RunPaused(Exception):
    """Stops an evaluation run before the current item (the runner stores a checkpoint). Not an LLMError,
    so the pipeline does not turn it into a per-item failure."""


class QuotaExhausted(RunPaused):
    """The provider refuses for lack of quota or balance: a persistent 429, or DeepSeek's 402
    Insufficient Balance. Pausing beats recording every remaining item as a failure."""


@dataclass
class LLMResponse:
    text: str
    request_model: str
    response_model: str | None
    thinking: str
    provider: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int = 0
    finish_reason: str | None = None
    # length of message.reasoning_content in the response (0 when thinking is really off)
    reasoning_chars: int = 0
    # usage.completion_tokens_details.reasoning_tokens, when the provider reports it
    reasoning_tokens: int | None = None
    # cache hits inside prompt_tokens (Gemini native cachedContentTokenCount, DeepSeek prompt_cache_hit_tokens)
    cached_tokens: int | None = None
    # True when completion_tokens already contains reasoning_tokens (OpenAI convention, DeepSeek);
    # False for Gemini native, where candidatesTokenCount excludes thoughtsTokenCount
    output_includes_reasoning: bool = False
    # set by llm.budget.BudgetedLLM from the measured usage and config/llm_prices.yaml
    cost_usd: float | None = None


class LLMClient(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> LLMResponse: ...


def thinking_options(provider: str, level: str) -> dict[str, Any]:
    """Keyword arguments for chat.completions.create that set the thinking level explicitly.

    gemini:   top-level reasoning_effort only (it cannot be combined with thinking_config; thinking
              cannot be switched off on Gemini 3+ models).
    deepseek: extra_body thinking {"type": enabled|disabled}; when enabled, reasoning_effort too.
    """
    if provider == "gemini":
        return {"reasoning_effort": level}
    if provider == "deepseek":
        if level == "off":
            return {"extra_body": {"thinking": {"type": "disabled"}}}
        return {"extra_body": {"thinking": {"type": "enabled"}}, "reasoning_effort": level}
    raise ValueError(f"unknown provider {provider!r}")


class OpenAICompatClient:
    def __init__(self, settings: Settings, *, provider: str | None = None, http_client: Any = None,
                 timeout_s: float = 60.0, max_retries: int = 1,
                 max_output_tokens: int | None = None):
        """max_output_tokens: sent as max_tokens when given (services: it bounds the cost of a call, S4-20)."""
        from openai import OpenAI

        cfg = settings.llm(provider)
        self._secret = cfg.api_key.get()
        self.provider = cfg.provider
        self.model = cfg.model
        self.thinking = cfg.thinking
        self.base_url = cfg.base_url
        self.temperature = cfg.temperature  # None: not sent (provider ignores / deprecates it)
        self.max_output_tokens = max_output_tokens
        self._client = OpenAI(
            api_key=self._secret,
            base_url=cfg.base_url,
            timeout=timeout_s,
            max_retries=max_retries,  # retries on connection errors / 5xx / 429, handled by the SDK
            http_client=http_client,
        )

    def _scrub(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        t0 = time.perf_counter()
        sampling = {} if self.temperature is None else {"temperature": self.temperature}
        if self.max_output_tokens is not None:
            sampling["max_tokens"] = self.max_output_tokens
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                **sampling,
                **thinking_options(self.provider, self.thinking),
            )
        except Exception as e:  # noqa: BLE001 - normalise every SDK/transport error
            status = getattr(e, "status_code", None)
            if status in (402, 429):    # after the SDK's retries: balance or quota, the run pauses
                raise QuotaExhausted(self._scrub(f"HTTP {status}: {type(e).__name__}: {e}"[:500])) from None
            from openai import APIConnectionError
            refused = type(e.__cause__).__name__ in {"ConnectError", "ConnectTimeout"}   # never sent (httpx classes)
            raise LLMError(self._scrub(f"{type(e).__name__}: {e}"),
                           retryable=isinstance(e, APIConnectionError) or (status or 0) >= 500,
                           maybe_billed=status is None and not refused) from None
        latency = int((time.perf_counter() - t0) * 1000)
        choice = resp.choices[0] if resp.choices else None
        usage = getattr(resp, "usage", None)
        details = getattr(usage, "completion_tokens_details", None)
        return LLMResponse(
            text=(choice.message.content or "") if choice else "",
            request_model=self.model,
            response_model=getattr(resp, "model", None),
            thinking=self.thinking,
            provider=self.provider,
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            latency_ms=latency,
            finish_reason=getattr(choice, "finish_reason", None) if choice else None,
            reasoning_chars=len(getattr(choice.message, "reasoning_content", None) or "") if choice else 0,
            reasoning_tokens=getattr(details, "reasoning_tokens", None),
            cached_tokens=_cached_tokens(usage),
            output_includes_reasoning=True,
        )

    def list_models(self) -> list[str]:
        """GET /models (ids as the provider returns them)."""
        try:
            return sorted(m.id for m in self._client.models.list())
        except Exception as e:  # noqa: BLE001
            raise LLMError(self._scrub(f"{type(e).__name__}: {e}")) from None


def _cached_tokens(usage: Any) -> int | None:
    """DeepSeek: usage.prompt_cache_hit_tokens (= prompt_tokens_details.cached_tokens, API reference
    read 2026-12-07); OpenAI-style providers: prompt_tokens_details.cached_tokens."""
    hit = getattr(usage, "prompt_cache_hit_tokens", None)
    if hit is None:
        hit = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None)
    return hit


@dataclass
class FakeLLM:
    """Returns scripted replies in order; records every request. For tests and demos only."""

    replies: list[str]
    model: str = "fake-llm"
    provider: str = "fake"
    thinking: str = "n/a"
    temperature: float | None = None
    calls: list[list[dict[str, str]]] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "FakeLLM":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        replies = data["replies"] if isinstance(data, dict) else data
        return cls(replies=[str(r) for r in replies])

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        self.calls.append(messages)
        if len(self.calls) > len(self.replies):
            raise LLMError("FakeLLM ran out of scripted replies")
        text = self.replies[len(self.calls) - 1]
        return LLMResponse(text=text, request_model=self.model, response_model=self.model,
                           thinking=self.thinking, provider=self.provider, prompt_tokens=sum(len(m["content"]) for m in messages) // 4,
                           completion_tokens=len(text) // 4, latency_ms=0, finish_reason="stop")
