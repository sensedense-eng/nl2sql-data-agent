"""LLM access: DeepSeek through its OpenAI-compatible API, plus a scripted fake for tests.

- Model id comes from settings (DEEPSEEK_MODEL); never hard-coded here.
- Thinking mode is switched explicitly on every request (DEEPSEEK_THINKING), because the
  provider's default is "on".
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
    """LLM call failed. The message never contains the API key."""


@dataclass
class LLMResponse:
    text: str
    request_model: str
    response_model: str | None
    thinking: bool
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int = 0
    finish_reason: str | None = None
    # length of message.reasoning_content in the response (0 when thinking is really off)
    reasoning_chars: int = 0


class LLMClient(Protocol):
    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LLMResponse: ...


def thinking_options(enabled: bool) -> dict[str, Any]:
    """Request-body extension that switches DeepSeek thinking mode explicitly."""
    return {"thinking": {"type": "enabled" if enabled else "disabled"}}


class DeepSeekClient:
    def __init__(self, settings: Settings, *, http_client: Any = None, timeout_s: float = 60.0):
        from openai import OpenAI

        api_key, model = settings.require_llm()
        self._secret = api_key.get()
        self.model = model
        self.thinking = settings.deepseek_thinking
        self._client = OpenAI(
            api_key=self._secret,
            base_url=settings.deepseek_base_url,
            timeout=timeout_s,
            max_retries=1,  # one retry on connection errors / 5xx / 429, handled by the SDK
            http_client=http_client,
        )

    def _scrub(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LLMResponse:
        t0 = time.perf_counter()
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                extra_body=thinking_options(self.thinking),
            )
        except Exception as e:  # noqa: BLE001 - normalise every SDK/transport error
            raise LLMError(self._scrub(f"{type(e).__name__}: {e}")) from None
        latency = int((time.perf_counter() - t0) * 1000)
        choice = resp.choices[0] if resp.choices else None
        usage = getattr(resp, "usage", None)
        return LLMResponse(
            text=(choice.message.content or "") if choice else "",
            request_model=self.model,
            response_model=getattr(resp, "model", None),
            thinking=self.thinking,
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            latency_ms=latency,
            finish_reason=getattr(choice, "finish_reason", None) if choice else None,
            reasoning_chars=len(getattr(choice.message, "reasoning_content", None) or "") if choice else 0,
        )


@dataclass
class FakeLLM:
    """Returns scripted replies in order; records every request. For tests and demos only."""

    replies: list[str]
    model: str = "fake-llm"
    calls: list[list[dict[str, str]]] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "FakeLLM":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        replies = data["replies"] if isinstance(data, dict) else data
        return cls(replies=[str(r) for r in replies])

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LLMResponse:
        self.calls.append(messages)
        if len(self.calls) > len(self.replies):
            raise LLMError("FakeLLM ran out of scripted replies")
        text = self.replies[len(self.calls) - 1]
        return LLMResponse(text=text, request_model=self.model, response_model=self.model,
                           thinking=False, prompt_tokens=sum(len(m["content"]) for m in messages) // 4,
                           completion_tokens=len(text) // 4, latency_ms=0, finish_reason="stop")
