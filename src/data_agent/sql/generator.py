"""Prompt construction and SQL extraction from the LLM reply."""
from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from string import Template

from data_agent.llm.client import LLMClient, LLMResponse

PROMPT_VERSION = "gen-v1"

_FENCE = re.compile(r"```[ \t]*([A-Za-z]*)[ \t]*\r?\n(.*?)```", re.S)
_SQL_LANGS = {"", "sql", "postgresql", "postgres", "psql", "pgsql"}
_CANNOT = re.compile(r"^\s*CANNOT_ANSWER\s*:\s*(.*)$", re.M)
_STARTS_LIKE_SQL = re.compile(r"^\s*(SELECT|WITH)\b", re.I)


@dataclass
class Extraction:
    sql: str | None
    error_code: str | None = None   # no_sql / multiple_sql / cannot_answer / empty
    detail: str = ""


@dataclass
class Generation:
    extraction: Extraction
    response: LLMResponse
    messages: list[dict[str, str]]


def _prompt(name: str) -> str:
    return resources.files("data_agent.llm.prompts").joinpath(name).read_text(encoding="utf-8")


def build_messages(question: str, schema_text: str) -> list[dict[str, str]]:
    user = Template(_prompt("generate_sql_user.txt")).safe_substitute(schema=schema_text, question=question)
    return [{"role": "system", "content": _prompt("generate_sql_system.txt")},
            {"role": "user", "content": user}]


def extract_sql(text: str) -> Extraction:
    if not text or not text.strip():
        return Extraction(None, "empty")
    blocks = [body for lang, body in _FENCE.findall(text) if lang.lower() in _SQL_LANGS]
    if len(blocks) > 1:
        return Extraction(None, "multiple_sql", f"{len(blocks)} code blocks")
    if len(blocks) == 1:
        sql = blocks[0].strip().rstrip(";").strip()
        return Extraction(sql, None) if sql else Extraction(None, "empty")
    m = _CANNOT.search(text)
    if m:
        return Extraction(None, "cannot_answer", m.group(1).strip())
    if _STARTS_LIKE_SQL.match(text):
        return Extraction(text.strip().rstrip(";").strip(), None)
    return Extraction(None, "no_sql", text.strip()[:200])


def generate(llm: LLMClient, question: str, schema_text: str) -> Generation:
    messages = build_messages(question, schema_text)
    resp = llm.complete(messages)  # temperature: per provider (config.PROVIDERS)
    return Generation(extract_sql(resp.text), resp, messages)
