"""Execution-feedback self-repair (design §1.6, stage 3 task T6).

Two independent switches on the Pipeline:
    repair_on_error  the query failed: execution error, timeout, or a guard rejection of the repairable
                     category. Security rejections (guard category "security", database privilege errors,
                     protocol violations) never trigger a repair.
    repair_on_empty  the query returned 0 rows (an empty result can be the right answer, or the effect of
                     row-level security; the fixed instruction forbids widening the question's filters).
At most MAX_REPAIRS repair calls per question, whatever triggered them.

A repair continues the generation conversation: the original messages, the previous SQL as the assistant's
reply, then a fixed feedback message (llm/prompts/*repair*.txt) with the error text or the empty-result note.
The conversation prefix is unchanged, so provider prompt caches still apply.

Stops early when the model returns the same SQL (normalised) or no SQL. The intent check: every
"column = literal" condition in a WHERE clause of the previous SQL must still compare that literal with
= or IN in a WHERE clause of the repaired SQL (literals compared case-insensitively, so a case fix such as
'sp' -> 'SP' is allowed, but dropping or loosening the filter is not; the column may change, so an
"unknown column" repair can rename it). A repair that fails the check is invalidated: the previous result
stands and repairing stops.
"""
from __future__ import annotations

from string import Template

import sqlglot
from sqlglot import exp

VERSION = "repair-v1"
MAX_REPAIRS = 2
MAX_ERROR_CHARS = 500

# triggers
ERROR, GUARD, TIMEOUT, EMPTY = "error", "guard", "timeout", "empty"


def _parse(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(sql, dialect="postgres")
    except Exception:   # noqa: BLE001 -- an unparsable SQL has no conditions to keep
        return None


def _literal(node: exp.Expression) -> str | None:
    if isinstance(node, exp.Literal):
        return node.this.strip().lower()
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        return "-" + node.this.this.strip().lower()
    return None


def _where_nodes(tree: exp.Expression) -> list[exp.Expression]:
    return [w for w in tree.find_all(exp.Where)]


def kept_literals(sql: str) -> set[str]:
    """Literals compared with = to a column inside a WHERE clause (the conditions a repair must keep)."""
    tree = _parse(sql)
    if tree is None:
        return set()
    out: set[str] = set()
    for w in _where_nodes(tree):
        for eq in w.find_all(exp.EQ):
            for a, b in ((eq.left, eq.right), (eq.right, eq.left)):
                if isinstance(a, exp.Column):
                    lit = _literal(b)
                    if lit is not None:
                        out.add(lit)
    return out


def compared_literals(sql: str) -> set[str]:
    """Literals compared with = or IN inside a WHERE clause."""
    tree = _parse(sql)
    if tree is None:
        return set()
    out: set[str] = set()
    for w in _where_nodes(tree):
        for eq in w.find_all(exp.EQ):
            for side in (eq.left, eq.right):
                lit = _literal(side)
                if lit is not None:
                    out.add(lit)
        for in_ in w.find_all(exp.In):
            for e in in_.expressions:
                lit = _literal(e)
                if lit is not None:
                    out.add(lit)
    return out


def missing_conditions(previous_sql: str, repaired_sql: str) -> list[str]:
    """Literals the previous SQL filtered on (column = literal in WHERE) that the repair no longer compares."""
    return sorted(kept_literals(previous_sql) - compared_literals(repaired_sql))


def normalize(sql: str) -> str:
    tree = _parse(sql)
    if tree is not None:
        try:
            return tree.sql(dialect="postgres", normalize=True)
        except Exception:   # noqa: BLE001
            pass
    return " ".join(sql.split()).lower()


def same_sql(a: str, b: str) -> bool:
    return normalize(a) == normalize(b)


def feedback(template: str, trigger: str, error: str = "") -> str:
    """The user message of a repair turn. template: the prompt file text for this trigger."""
    return Template(template).safe_substitute(error=error[:MAX_ERROR_CHARS].strip(), trigger=trigger)


def continue_messages(messages: list[dict[str, str]], previous_sql: str, user_text: str) -> list[dict[str, str]]:
    return [*messages, {"role": "assistant", "content": f"```sql\n{previous_sql}\n```"},
            {"role": "user", "content": user_text}]
