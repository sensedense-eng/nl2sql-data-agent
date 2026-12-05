"""Check an LLM provider's key without spending a completion: GET /models, then look up the configured model.

    python scripts/check_llm.py                 # LLM_PROVIDER from .env
    python scripts/check_llm.py --provider deepseek

Prints model ids only; never the key. Thinking levels are not part of the /models answer: they come from the
provider's docs (decision log L28) and are confirmed by the smoke test's recorded request.
"""
from __future__ import annotations

import argparse
import sys

from data_agent.config import PROVIDERS, ConfigError, load_settings
from data_agent.llm.client import LLMError, OpenAICompatClient


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=list(PROVIDERS))
    args = ap.parse_args(argv)
    try:
        client = OpenAICompatClient(load_settings(), provider=args.provider)
        ids = client.list_models()
    except (ConfigError, LLMError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"provider={client.provider} base_url={client.base_url} models={len(ids)}")
    for i in ids:
        print(f"  {i}")
    wanted = client.model
    found = wanted in ids or f"models/{wanted}" in ids
    print(f"configured model {wanted!r}: {'available' if found else 'NOT in the list'}; thinking={client.thinking}")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
