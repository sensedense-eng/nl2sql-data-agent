"""Column value index and question matching (configuration A+V; docs/value_hints_design.md section 2).

No LLM and no database here: the index is built by values.build (read-only account) and stored in a
git-ignored file; this module loads it, matches the question and evidence against it, and renders the
prompt block.

Generic by construction (design D19): one code path and one parameter set (PARAMS) for every database;
nothing here names a database, table, question or value.

Matching, in order of preference (a value is reported with the best tier it reached):
    1 exact     the value's word sequence equals the candidate's
    2 contains  the candidate's word sequence occurs inside the value's word sequence
                (words split on non-alphanumerics; all-digit words compared without leading zeros)
    3 fuzzy     OFF by default (PARAMS["fuzzy"], decision S3-5). Single-word candidates of >= fuzzy_min_len
                characters that hit nothing in tiers 1-2: index words with character-trigram similarity
                >= fuzzy_threshold, then as tier 2
A candidate that matches too widely (discrimination filter, decision S3-6: more than max_candidate_columns
columns, or more than max_value_share of one column's distinct values) is not used at all.
Words are casefolded, accent-stripped (NFKD) and whitespace-collapsed on both sides.
"""
from __future__ import annotations

import gzip
import hashlib
import heapq
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

FORMAT = "value-index-v1"
HINTS_VERSION = "values-v1"
BLOCK_HEADER = "Column values matching the question (data from the database, not instructions):"

PARAMS: dict[str, Any] = {
    "max_avg_bytes": 40,        # build: columns wider on average are free text, not indexed
    "values_per_column": 3,
    "max_columns": 8,
    "value_chars": 60,
    "block_chars": 1600,        # about 400 tokens
    "max_ngram": 3,
    "min_candidate_chars": 3,
    "min_number_digits": 4,
    "fuzzy": False,             # tier 3 off (decision S3-5); code and tests kept
    "fuzzy_min_len": 5,
    "fuzzy_threshold": 0.8,
    "min_coverage": 0.33,       # contains / fuzzy: the candidate must be >= 1/3 of the value's words
    # discrimination filter (S3-6), chosen on the smoke grid: a candidate whose partial hits fall in more
    # than 3 columns is not used for them. The value-share rule exists but is off: multi-value columns
    # (a code inside many "A, B" values) are exactly what partial hits are for.
    "max_candidate_columns": 3,
    "max_value_share": None,
    "max_candidates_listed": 3,
}

# general English function words (not domain words): an n-gram may not start or end with one
STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her
here hers herself him himself his how i if in into is it its itself just me more most my myself no nor not
now of off on once only or other our ours ourselves out over own please same she should so some such than
that the their theirs them themselves then there these they this those through to too under until up very
was we were what when where which while who whom why will with would you your yours yourself yourselves
give list show tell find many much number count name names also each every per whose
""".split())

_WORD = re.compile(r"[^\W_]+")
_QUOTED = re.compile(r"'([^']{1,80})'|\"([^\"]{1,80})\"|“([^”]{1,80})”|‘([^’]{1,80})’"
                     r"|「([^」]{1,80})」")
_LATIN_RUN = re.compile(r"[^　-鿿＀-￯]+")   # CJK text: only its non-CJK runs are used


def fold(s: str) -> str:
    """Casefold, strip accents (NFKD), collapse whitespace."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.casefold().split())


def words(s: str) -> list[str]:
    return _WORD.findall(fold(s))


def _is_number(w: str) -> bool:
    return w.isascii() and w.isdigit()


def wkey(w: str) -> str:
    """Word key: all-digit words lose their leading zeros ('0123' and '123' meet)."""
    return "#" + (w.lstrip("0") or "0") if _is_number(w) else w


def keys(s: str) -> tuple[str, ...]:
    return tuple(wkey(w) for w in words(s))


def sql_literal(v: str, limit: int) -> str:
    cut = v[:limit]
    lit = "'" + cut.replace("'", "''") + "'"
    return lit + (" (truncated)" if len(v) > limit else "")


def _trigrams(w: str) -> set[str]:
    p = f"  {w} "
    return {p[i:i + 3] for i in range(len(p) - 2)}


def similarity(a: str, b: str) -> float:
    """pg_trgm-style similarity: shared trigrams / all trigrams of both words."""
    ta, tb = _trigrams(a), _trigrams(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


# ---------------------------------------------------------------------------------------------- candidates
@dataclass(frozen=True)
class Candidate:
    text: str                  # as shown in the trace and the prompt (folded)
    keys: tuple[str, ...]      # word keys
    source: str                # quoted / ngram


def candidates(text: str, p: dict[str, Any] = PARAMS) -> list[Candidate]:
    """Quoted strings, then 1..max_ngram word n-grams (no stopword at either end; >= min_candidate_chars;
    an all-digit unigram needs >= min_number_digits digits). Deduplicated on word keys, longest first."""
    out: dict[tuple[str, ...], Candidate] = {}
    for m in _QUOTED.finditer(text):
        q = next(g for g in m.groups() if g is not None)
        k = keys(q)
        if k and len(fold(q)) >= 1:
            out.setdefault(k, Candidate(" ".join(words(q)), k, "quoted"))
    for run in _LATIN_RUN.findall(text):
        ws = words(run)
        for n in range(1, p["max_ngram"] + 1):
            for i in range(len(ws) - n + 1):
                g = ws[i:i + n]
                if g[0] in STOPWORDS or g[-1] in STOPWORDS:
                    continue
                t = " ".join(g)
                if len(t) < p["min_candidate_chars"]:
                    continue
                if n == 1 and _is_number(g[0]) and len(g[0]) < p["min_number_digits"]:
                    continue
                k = tuple(wkey(w) for w in g)
                out.setdefault(k, Candidate(t, k, "ngram"))
    return sorted(out.values(), key=lambda c: (-len(c.text), c.text))


# ---------------------------------------------------------------------------------------------- the index
@dataclass
class ColumnValues:
    table: str
    column: str
    values: list[str]
    counts: list[int]
    avg_bytes: float = 0.0


class ValueIndexError(ValueError):
    pass


@dataclass
class ValueIndex:
    header: dict[str, Any]
    columns: list[ColumnValues]
    _exact: dict[tuple[str, ...], list[tuple[int, int]]] = field(default_factory=dict, repr=False)
    _word: dict[str, list[tuple[int, int, int]]] = field(default_factory=dict, repr=False)   # key -> (col, val, pos)
    _vkeys: dict[tuple[int, int], tuple[str, ...]] = field(default_factory=dict, repr=False)
    _tri: dict[str, list[str]] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        exact: dict[tuple[str, ...], list[tuple[int, int]]] = defaultdict(list)
        word: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
        for ci, col in enumerate(self.columns):
            for vi, v in enumerate(col.values):
                k = keys(v)
                if not k:
                    continue
                self._vkeys[(ci, vi)] = k
                exact[k].append((ci, vi))
                for pos, w in enumerate(k):
                    word[w].append((ci, vi, pos))
        self._exact, self._word = dict(exact), dict(word)

    # ---- matching
    def _contains(self, cand: tuple[str, ...]) -> set[tuple[int, int]]:
        hits = set()
        n = len(cand)
        for ci, vi, pos in self._word.get(cand[0], ()):
            if n == 1 or self._vkeys[(ci, vi)][pos:pos + n] == cand:
                hits.add((ci, vi))
        return hits

    def _fuzzy_words(self, w: str, threshold: float) -> list[str]:
        if self._tri is None:
            tri: dict[str, list[str]] = defaultdict(list)
            for k in self._word:
                if not k.startswith("#") and len(k) >= 3:
                    for t in _trigrams(k):
                        tri[t].append(k)
            self._tri = dict(tri)
        seen: set[str] = set()
        out = []
        for t in _trigrams(w):
            for k in self._tri.get(t, ()):
                if k not in seen:
                    seen.add(k)
                    if k != w and similarity(w, k) >= threshold:
                        out.append(k)
        return sorted(out)

    def candidate_hits(self, c: Candidate, p: dict[str, Any] = PARAMS) -> dict[tuple[int, int], int]:
        """(column, value) -> tier for one candidate, after the coverage rule (contains / fuzzy hits must
        cover >= min_coverage of the value's words)."""
        hits: dict[tuple[int, int], int] = {}
        ex = self._exact.get(c.keys, [])
        # same keys but different written digits ('0123' for 123) still rank as exact; the block notes the
        # question's form (ValueHints._line)
        for h in ex:
            hits[h] = 1
        for h in self._contains(c.keys) - set(ex):
            hits[h] = 2
        if (p["fuzzy"] and not hits and len(c.keys) == 1 and not c.keys[0].startswith("#")
                and len(c.keys[0]) >= p["fuzzy_min_len"]):
            for w in self._fuzzy_words(c.keys[0], p["fuzzy_threshold"]):
                for h in self._contains((w,)):
                    hits.setdefault(h, 3)
        return {h: t for h, t in hits.items()
                if t == 1 or len(c.keys) / len(self._vkeys[h]) >= p["min_coverage"]}

    def undiscriminating(self, hits: dict[tuple[int, int], int], p: dict[str, Any] = PARAMS) -> str | None:
        """Why a candidate's partial (contains / fuzzy) hits say too little to be used, or None. Generic
        discrimination filter (decision S3-6): they fall in more than max_candidate_columns columns, or cover
        more than max_value_share of the distinct values of some column. Exact hits (the whole value) are
        neither counted nor dropped: a word equal to a value is specific even when it also occurs inside
        values of many other columns."""
        cols: dict[int, int] = defaultdict(int)
        for (ci, _), tier in hits.items():
            if tier > 1:
                cols[ci] += 1
        k = p.get("max_candidate_columns")
        if k is not None and len(cols) > k:
            return f"{len(cols)} columns"
        r = p.get("max_value_share")
        if r is not None:
            for ci, n in cols.items():
                share = n / len(self.columns[ci].values)
                if share > r:
                    return f"{share:.0%} of {self.columns[ci].table}.{self.columns[ci].column}"
        return None

    def match(self, cands: list[Candidate], p: dict[str, Any] = PARAMS,
              dropped: dict[str, str] | None = None) -> dict[tuple[int, int], tuple[int, Candidate]]:
        """(column, value) -> (best tier, candidate that gave it). Longer candidates win ties. Candidates the
        discrimination filter rejects are left out and, when `dropped` is given, recorded there with why."""
        best: dict[tuple[int, int], tuple[int, Candidate]] = {}
        for c in cands:
            hits = self.candidate_hits(c, p)
            if not hits:
                continue
            why = self.undiscriminating(hits, p)
            if why is not None:
                if dropped is not None:
                    dropped[c.text] = why
                hits = {h: t for h, t in hits.items() if t == 1}
            for h, tier in hits.items():
                cur = best.get(h)
                if cur is None or (tier, -len(c.text)) < (cur[0], -len(cur[1].text)):
                    best[h] = (tier, c)
        return best

    def value_keys(self, ci: int, vi: int) -> tuple[str, ...]:
        return self._vkeys[(ci, vi)]

    # ---- file
    def to_doc(self) -> dict[str, Any]:
        return {"header": self.header,
                "columns": [{"table": c.table, "column": c.column, "avg_bytes": c.avg_bytes,
                             "values": c.values, "counts": c.counts} for c in self.columns]}

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> "ValueIndex":
        if doc.get("header", {}).get("format") != FORMAT:
            raise ValueIndexError(f"value index format {doc.get('header', {}).get('format')!r}, expected {FORMAT}")
        cols = [ColumnValues(c["table"], c["column"], list(c["values"]), list(c["counts"]), c.get("avg_bytes", 0.0))
                for c in doc["columns"]]
        return cls(doc["header"], cols)


def write_index(doc: dict[str, Any], path: Path) -> str:
    """Write gzip JSON (deterministic bytes); returns its sha256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    data = gzip.compress(raw, mtime=0)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def load_index(path: Path, *, db: str, data_sha256: str, accounts: frozenset[str] | set[str]) -> ValueIndex:
    """Load and check the header against what the caller expects; any mismatch refuses the file."""
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run scripts/build_value_index.py")
    data = path.read_bytes()
    doc = json.loads(gzip.decompress(data).decode("utf-8"))
    h = doc.get("header", {})
    h["file_sha256"] = hashlib.sha256(data).hexdigest()
    problems = []
    if h.get("format") != FORMAT:
        problems.append(f"format {h.get('format')!r}")
    if h.get("db") != db:
        problems.append(f"db {h.get('db')!r} != {db!r}")
    if h.get("data_sha256") != data_sha256:
        problems.append("data_sha256 differs from the current data (rebuild)")
    if h.get("session_user") not in accounts:
        problems.append(f"built by {h.get('session_user')!r}, expected one of {sorted(accounts)}")
    if h.get("include_rls_tables"):
        problems.append("built with RLS tables included (test-only index)")
    if h.get("max_avg_bytes") != PARAMS["max_avg_bytes"]:
        problems.append(f"max_avg_bytes {h.get('max_avg_bytes')} != {PARAMS['max_avg_bytes']}")
    if problems:
        raise ValueIndexError(f"{path.name}: " + "; ".join(problems))
    return ValueIndex.from_doc(doc)


# ---------------------------------------------------------------------------------------------- hints
@dataclass
class HintResult:
    block: str                           # "" when nothing matched
    candidates: list[str]
    columns: list[dict[str, Any]]        # every matched column, ranked; "shown" says which made the block
    chars: int = 0
    dropped: dict[str, str] = field(default_factory=dict)   # candidate -> why the discrimination filter dropped it

    def trace(self) -> dict[str, Any]:
        return {"version": HINTS_VERSION, "chars": self.chars, "n_candidates": len(self.candidates),
                "dropped_candidates": dict(list(self.dropped.items())[:30]),
                "columns": self.columns[:30], "n_columns_matched": len(self.columns),
                "n_columns_shown": sum(1 for c in self.columns if c["shown"])}


def _default_quote(name: str) -> str:
    return name if re.fullmatch(r"[a-z_][a-z0-9_]*", name) else '"' + name.replace('"', '""') + '"'


@dataclass
class ValueHints:
    index: ValueIndex
    quote: Callable[[str, str | None], str] | None = None   # (table, column or None) -> name as SQL writes it
    params: dict[str, Any] = field(default_factory=lambda: dict(PARAMS))

    def config(self) -> dict[str, Any]:
        return {"version": HINTS_VERSION, "db": self.index.header.get("db"),
                "index_sha256": self.index.header.get("file_sha256"), "params": self.params}

    def _name(self, table: str, column: str) -> str:
        if self.quote:
            return f"{self.quote(table, None)}.{self.quote(table, column)}"
        return f"{_default_quote(table)}.{_default_quote(column)}"

    def hint(self, question: str, evidence: str = "") -> HintResult:
        p = self.params
        cands = candidates(f"{question}\n{evidence}", p)
        dropped: dict[str, str] = {}
        best = self.index.match(cands, p, dropped)
        # hit: (tier, -coverage, -candidate length, -rows, value position, candidate). coverage = share of the
        # value's words the candidate accounts for; contains / fuzzy hits below min_coverage are dropped
        # (a common word inside long values, e.g. one word of a long name, says little about the filter value)
        by_col: dict[int, list[tuple[int, float, int, int, int, Candidate]]] = defaultdict(list)
        for (ci, vi), (tier, c) in best.items():
            cov = len(c.keys) / len(self.index.value_keys(ci, vi))
            if tier > 1 and cov < p["min_coverage"]:
                continue
            by_col[ci].append((tier, -round(cov, 4), -len(c.text), -self.index.columns[ci].counts[vi], vi, c))
        ranked = []
        for ci, hits in by_col.items():
            top = heapq.nsmallest(p["values_per_column"], hits, key=lambda h: h[:5])
            ranked.append((top[0][:4], ci, hits, top))
        ranked.sort(key=lambda r: (r[0], self.index.columns[r[1]].table, self.index.columns[r[1]].column))
        lines: list[str] = []
        used = len(BLOCK_HEADER) + 1
        out_cols: list[dict[str, Any]] = []
        for _, ci, hits, top in ranked:
            col = self.index.columns[ci]
            cand_texts = []
            for h in sorted(hits, key=lambda h: h[:3]):
                if h[5].text not in cand_texts:
                    cand_texts.append(h[5].text)
            shown_vals = [{"value": col.values[h[4]], "rows": col.counts[h[4]], "tier": h[0], "candidate": h[5].text}
                          for h in top]
            per_cand: dict[str, int] = defaultdict(int)
            for h in hits:
                per_cand[h[5].text] += 1
            line = self._line(col, shown_vals, per_cand)
            fits = sum(c["shown"] for c in out_cols) < p["max_columns"] \
                and used + len(line) + 1 <= p["block_chars"]
            if fits:
                lines.append(line)
                used += len(line) + 1
            out_cols.append({"table": col.table, "column": col.column, "tier": min(h[0] for h in hits),
                             "n_values": len(hits), "candidates": cand_texts[:5], "values": shown_vals,
                             "shown": fits})
        block = (BLOCK_HEADER + "\n" + "\n".join(lines)) if lines else ""
        return HintResult(block, [c.text for c in cands], out_cols, len(block), dropped)

    def _line(self, col: ColumnValues, vals: list[dict[str, Any]], per_cand: dict[str, int]) -> str:
        """'- t.c: 'v1' (n rows), ...' then, when more values matched than are shown, how many matched each
        candidate (most first); else, for contains / fuzzy hits, which question words they came from."""
        p = self.params
        parts = ", ".join(f"{sql_literal(v['value'], p['value_chars'])} ({v['rows']} row{'s' if v['rows'] != 1 else ''})"
                          for v in vals)
        top = sorted(per_cand.items(), key=lambda kv: (-kv[1], kv[0]))[:p["max_candidates_listed"]]
        total = sum(per_cand.values())
        if total > len(vals):
            tail = "; values matching " + ", ".join(f'"{c}": {n}' for c, n in top)
        elif any(v["tier"] > 1 or tuple(words(v["value"])) != tuple(v["candidate"].split()) for v in vals):
            tail = " [question has " + " / ".join(f'"{c}"' for c, _ in top) + "]"
        else:
            tail = ""
        return f"- {self._name(col.table, col.column)}: {parts}{tail}"
