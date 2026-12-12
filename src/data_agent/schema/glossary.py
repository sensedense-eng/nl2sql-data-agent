"""Business glossary (semantic/glossary.yaml) as a prompt block (F3, configuration "A + glossary").

The whole glossary is added after the schema, not a retrieved part of it, so an evaluation measures the
glossary's content and not a retriever. The block is the same for every question: it stays in the provider's
prompt cache. with_sql=False leaves the `sql` hints out (text definitions only). The API, MCP server and CLI use the
text-only form by default (S4-15); Pipeline itself has it off, so an evaluation must ask for it.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from data_agent.config import PROJECT_ROOT

DEFAULT_GLOSSARY = PROJECT_ROOT / "semantic" / "glossary.yaml"
VERSION = "glossary-v1"
HEADER = "业务术语表（问题中出现这些说法时，按这里的口径计算和输出）："
NO_SQL = "(none)"      # a term without an SQL hint


@dataclass(frozen=True)
class Glossary:
    conventions: tuple[str, ...]
    terms: tuple[dict[str, Any], ...]
    sha256: str
    with_sql: bool = True

    def block(self) -> str:
        lines = [HEADER, "通用约定：", *(f"- {c}" for c in self.conventions), "术语："]
        for t in self.terms:
            aliases = f"（也说：{'、'.join(t['aliases'])}）" if t.get("aliases") else ""
            lines.append(f"- {t['term']}{aliases}：{t['definition'].strip()}")
            if self.with_sql and t.get("sql") and t["sql"] != NO_SQL:
                lines.append(f"  SQL 写法：{t['sql']}")
        return "\n".join(lines)

    def config(self) -> dict[str, Any]:
        return {"version": VERSION, "sha256": self.sha256, "with_sql": self.with_sql, "terms": len(self.terms),
                "chars": len(self.block())}


def load_glossary(path: Path = DEFAULT_GLOSSARY, *, with_sql: bool = True) -> Glossary:
    raw = path.read_bytes()
    doc = yaml.safe_load(raw.decode("utf-8"))
    names = [t["term"] for t in doc["terms"]]
    if len(names) != len(set(names)):
        raise ValueError(f"{path.name}: duplicate terms")
    # line endings depend on the checkout: hash the text with \n
    sha = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    return Glossary(tuple(doc["conventions"]), tuple(doc["terms"]), sha, with_sql)
