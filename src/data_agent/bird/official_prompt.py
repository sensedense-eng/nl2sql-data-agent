"""The official BIRD mini-dev baseline prompt (Q6; F2-1 calibration, stage 3 item 1).

Rendering follows the official check script baseline_inference/validate_baseline_inference.py at HF commit
5b256b5a (read 2026-12-07; the script's own sha256 is SCRIPT_SHA256), lines 65-67:
    block = (evidence + '\\n' if evidence else '') + question
    prompt = template.format(engine='PostgreSQL', schema=schemas[db_id], question_block=block)
The template and the PostgreSQL schema texts are verified twice before use: against our data lock and
against the hashes the official script hard-codes (TEMPLATE_SHA256, SCHEMA_SHA256['postgresql']).
The prompt is sent as one user message, as rendered. The official SQL extraction rule is not published;
this mode takes the last ```sql block of the reply (the template asks the model to think before the SQL),
see generator.extract_sql(last=True).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from data_agent.bird.lock import load_lock, verify
from data_agent.sql.generator import PromptSet

TEMPLATE = "hf_5b256b5a/baseline_inference/prompt_template.txt"
SCHEMAS = "hf_5b256b5a/baseline_inference/schemas/postgresql.json"
# hard-coded in the official validate_baseline_inference.py (HF commit 5b256b5a), lines 12-17
TEMPLATE_SHA256 = "62b75a140957583fb04f9cfa8962f704332f3e3cb437ddd2784783e9ee7b176a"
SCHEMA_SHA256_POSTGRESQL = "32b57c6e29601c6b6da629f38472c63b057279a14c4bb2678a20d4663a1d0799"
SCRIPT_SHA256 = "4bc633f61fc7048f7071080bdbdc9c0cae17b13d927406fcca2e9bfd1fc7478f"
ENGINE = "PostgreSQL"
VERSION = "bird-official-5b256b5a"


class OfficialPromptError(ValueError):
    pass


def load_official(lock: dict[str, Any] | None = None) -> tuple[str, dict[str, str]]:
    """(template, db_id -> schema text), both checked against the lock and the official hashes."""
    lock = lock or load_lock()
    template = verify(TEMPLATE, lock=lock).read_text(encoding="utf-8")     # as the script reads it
    if hashlib.sha256(template.encode()).hexdigest() != TEMPLATE_SHA256:
        raise OfficialPromptError("prompt template does not match the official TEMPLATE_SHA256")
    schema_bytes = verify(SCHEMAS, lock=lock).read_bytes()
    if hashlib.sha256(schema_bytes).hexdigest() != SCHEMA_SHA256_POSTGRESQL:
        raise OfficialPromptError("schema file does not match the official SCHEMA_SHA256['postgresql']")
    return template, json.loads(schema_bytes)


def render(template: str, schema: str, question: str, evidence: str) -> str:
    block = (evidence + "\n" if evidence else "") + question
    return template.format(engine=ENGINE, schema=schema, question_block=block)


def prompt_set(template: str, schemas: dict[str, str], db_id: str) -> PromptSet:
    """A PromptSet for one database: the official prompt as a single user message."""
    schema = schemas[db_id]

    def build(question: str, schema_text: str, evidence: str) -> list[dict[str, str]]:
        return [{"role": "user", "content": render(template, schema, question, evidence)}]
    return PromptSet(VERSION, "", "", builder=build, last_sql_block=True)
