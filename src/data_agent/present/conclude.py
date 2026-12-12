"""Text conclusion: LLM first, checked by numcheck; a template when the LLM cannot be used or fails.

Paths, in order:
    0 rows                          -> template (no LLM): "no rows", plus the scope note for regional roles
    1 row with a NULL cell          -> template (no LLM): NULL is "no value", never 0 and never "no sales";
                                       for regional roles it may be because the data is outside the scope (S3-16)
    no LLM configured               -> template
    LLM reply                       -> numcheck; any unmatched number, Chinese numeral, empty or over-long
                                       reply -> template (fallback_reason says why); a reply that copies
                                       ECHO_CHARS or more consecutive characters of a long text cell -> template
                                       ("echo": free text in the data, e.g. a review, may carry injected content)
Templates never repeat text cells longer than SHORT_TEXT characters ("（长文本，见表格）").
For a regional role (sp, rj) the conclusion states the data scope exactly once: the LLM is asked to say it
(SCOPE_PROMPT); if its accepted reply does not (mentions_scope), the fixed SCOPE_NOTE is added here.
Template conclusions always carry the fixed note (present-v4, stage 4 polish). The scope is given as a REASON only
when a region the user named is missing from the result (asked of the LLM) or the result is empty, NULL or a lone
zero (templates): present-v5, after v4 blamed a low last quarter on the scope when the data simply ended.
When the pipeline passes the account's region, code decides which named states are missing (present.regions), the
LLM is told their names, and the fixed reason sentence is added if the conclusion still lacks it (present-v6).
The user is addressed as "你": the prompt gives the scope sentence word for word, and code rewrites "我有权限查看" or,
when "我" is the model speaking about itself, uses the template ("first_person", present.person, present-v7).

The LLM sees only the question and the result (at most MAX_PROMPT_ROWS rows, cells cut to MAX_CELL_CHARS),
both wrapped in markers and described as data. The client has no tools; nothing here can run SQL.
"""
from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass, field
from importlib import resources
from string import Template
from typing import Any, Sequence

from data_agent.llm.client import LLMClient, LLMError, LLMResponse
from data_agent.present import numcheck
from data_agent.present.chart import NUMBER, ChartSpec, choose_chart, column_kind
from data_agent.present.person import to_second_person
from data_agent.present.regions import missing_regions, prompt_sentence, reason_sentence, says_reason

VERSION = "present-v7"
MAX_PROMPT_ROWS = 30
MAX_CELL_CHARS = 200
MAX_CONCLUSION_CHARS = 300
SHORT_TEXT = 40          # text cells longer than this are free text: never repeated in a conclusion
ECHO_CHARS = 10          # an LLM reply sharing this many consecutive characters with free text is rejected
LONG_TEXT = "（长文本，见表格）"

SCOPE_NOTE = "（说明：你的账号只能查看部分地区的数据，以上结果只统计了你有权限查看的数据。）"
EMPTY_TEXT = "没有查到符合条件的数据。"
EMPTY_SCOPED = ("没有查到符合条件的数据。你的账号只能查看部分地区的数据；如果问的是权限范围以外的数据，"
                "这里不会显示，所以这个结果不能说明实际没有这样的数据。")
NULL_TEXT = "空值（NULL）表示没有可以计算的数据，不等于 0。"
NULL_SCOPED = ("你的账号只能查看部分地区的数据。查询结果为空值，可能是因为问到的数据不在你的权限范围内，"
               "所以不能据此认为实际数值为 0 或没有发生。")
ZERO_SCOPED = ("你的账号只能查看部分地区的数据。权限范围以外的数据不会被统计，所以查询结果为 0 "
               "可能是因为问到的数据不在你的权限范围内，不能据此认为实际数值为 0 或没有发生。")
# T9 (present-v2): told to the conclusion model for regional roles; a fixed sentence, not data
SCOPE_PROMPT = ("注意：用户的账号只能查看部分地区的数据，查询结果只包含这部分数据。结论中不要说"
                "\"全国\"\"所有地区\"\"全部\"，也不要把结果说成整体的数字。结论中用一句话说明范围，照写："
                "\"以上结果仅包含你有权限查看的地区的数据\"，其中的\"你\"指用户，不要改成\"我\"。范围只说明这一次，不要再写第二句意思相同的话。"
                "只有当用户点名问到的地区没有出现在结果中时，才在这句话中说明原因可能是权限范围；"
                "其他情况下不要提权限原因，也不要用权限范围解释数值的高低、变化或某个时间段数据少。")
# a reply containing one of these already states the scope; otherwise SCOPE_NOTE is added (present-v4)
SCOPE_MARKERS = ("权限", "部分地区")


def mentions_scope(text: str) -> bool:
    return any(m in text for m in SCOPE_MARKERS)

LLM, TEMPLATE = "llm", "template"


@dataclass
class Presentation:
    chart: ChartSpec
    conclusion: str
    source: str                                   # llm / template
    fallback_reason: str | None = None            # empty_result / null_single_row / zero_single_row_scoped /
                                                  # no_llm / llm_error / numcheck / echo / first_person /
                                                  # empty_reply / too_long
    numcheck: numcheck.NumCheck | None = None     # of the LLM reply, when there was one
    llm_text: str | None = None                   # the rejected or accepted LLM reply
    scoped: bool = False
    response: LLMResponse | None = field(default=None, repr=False)
    scope_note_added: bool = False                # the fixed SCOPE_NOTE was appended by code
    missing_regions: list[str] = field(default_factory=list)   # named states outside the scope, without data
    reason_added: bool = False                    # the sentence giving the scope as their reason was added by code
    person_fixed: bool = False                    # "我有权限" was rewritten to "你有权限" by code

    def as_dict(self) -> dict[str, Any]:
        return {"chart": self.chart.as_dict(), "conclusion": self.conclusion, "source": self.source,
                "fallback_reason": self.fallback_reason, "scoped": self.scoped,
                "scope_note_added": self.scope_note_added,
                "missing_regions": self.missing_regions, "reason_added": self.reason_added,
                "person_fixed": self.person_fixed,
                "numcheck": self.numcheck.as_dict() if self.numcheck else None, "llm_text": self.llm_text}


def _prompt(name: str) -> str:
    return resources.files("data_agent.llm.prompts").joinpath(name).read_text(encoding="utf-8")


def fmt(v: Any) -> str:
    """Display form of a cell; numbers keep at most 2 decimals (numcheck accepts the rounding)."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float) or isinstance(v, decimal.Decimal):
        f = float(v)
        return str(int(f)) if f == int(f) and abs(f) < 1e15 else f"{f:.2f}"
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return str(v)


def _cell(v: Any) -> str:
    text = fmt(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    # data must not be able to close the markers it is wrapped in
    text = text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    return text[:MAX_CELL_CHARS] + ("…" if len(text) > MAX_CELL_CHARS else "")


def zero_single_row(rows: Sequence[Sequence[Any]]) -> bool:
    """One row whose numeric cells are all 0 (at least one numeric cell): e.g. COUNT(*) filtered by RLS."""
    if len(rows) != 1:
        return False
    nums = [v for v in rows[0] if isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)]
    return bool(nums) and all(v == 0 for v in nums)


def build_messages(question: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], *,
                   scoped: bool = False, missing: Sequence[str] = ()) -> list[dict[str, str]]:
    shown = rows[:MAX_PROMPT_ROWS]
    table = "\n".join(["\t".join(_cell(c) for c in columns)] + ["\t".join(_cell(v) for v in r) for r in shown])
    safe_q = question.replace("<<<", "‹‹‹").replace(">>>", "›››")
    user = Template(_prompt("summarize_user.txt")).safe_substitute(
        question=safe_q, row_count=len(rows), shown=len(shown), table=table)
    if scoped:
        user += "\n\n" + SCOPE_PROMPT
        if missing:
            user += prompt_sentence(missing)
    return [{"role": "system", "content": _prompt("summarize_system.txt")}, {"role": "user", "content": user}]


def _short(v: Any) -> str:
    """A cell as a template repeats it: long free text is replaced, short labels are quoted as data."""
    if isinstance(v, str):
        return LONG_TEXT if len(v) > SHORT_TEXT else f"「{v}」"
    return fmt(v)


def _squash(s: str) -> str:
    return "".join(s.split()).lower()


def echoes(text: str, rows: Sequence[Sequence[Any]]) -> str | None:
    """The first ECHO_CHARS-long piece of a long text cell that the text repeats (whitespace and case
    ignored), or None."""
    t = _squash(text)
    for row in rows:
        for v in row:
            if isinstance(v, str) and len(v) > SHORT_TEXT:
                s = _squash(v)
                for i in range(len(s) - ECHO_CHARS + 1):
                    if s[i:i + ECHO_CHARS] in t:
                        return s[i:i + ECHO_CHARS]
    return None


def template_conclusion(columns: Sequence[str], rows: Sequence[Sequence[Any]], *, scoped: bool) -> str:
    """Deterministic conclusion from the result only; it passes numcheck by construction."""
    if not rows:
        return EMPTY_SCOPED if scoped else EMPTY_TEXT
    if len(rows) == 1:
        parts = [f"{c}：{'空值（NULL）' if v is None else _short(v)}" for c, v in zip(columns, rows[0])]
        text = "查询结果：" + "；".join(parts) + "。"
        if any(v is None for v in rows[0]):
            text += NULL_TEXT + (NULL_SCOPED if scoped else "")
        elif scoped and zero_single_row(rows):
            text += ZERO_SCOPED
        return text
    text = f"查询返回 {len(rows)} 行。"
    kinds = [column_kind(c, [r[i] for r in rows]) for i, c in enumerate(columns)]
    num = next((i for i, k in enumerate(kinds) if k == NUMBER), None)
    label = next((i for i, k in enumerate(kinds) if k != NUMBER), None)
    if num is not None and label is not None:
        vals = [(r[num], r[label]) for r in rows if r[num] is not None]
        if vals:
            hi = max(vals, key=lambda x: float(x[0]))
            lo = min(vals, key=lambda x: float(x[0]))
            text += (f"{columns[num]} 最高的是 {_short(hi[1])}（{fmt(hi[0])}），"
                     f"最低的是 {_short(lo[1])}（{fmt(lo[0])}）。")
    else:
        text += "详见表格。"
    return text


class Presenter:
    """llm: the conclusion model (None = template only). Only question and result go in."""

    def __init__(self, llm: LLMClient | None = None):
        self.llm = llm

    def config(self) -> dict[str, Any]:
        return {"version": VERSION, "llm": self.llm is not None, "max_prompt_rows": MAX_PROMPT_ROWS,
                "max_cell_chars": MAX_CELL_CHARS, "max_conclusion_chars": MAX_CONCLUSION_CHARS,
                "short_text": SHORT_TEXT, "echo_chars": ECHO_CHARS}

    def present(self, question: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], *,
                scoped: bool, region: str | None = None) -> Presentation:
        """region: the state the rows were cut to by RLS; None when unknown or when the result was not cut
        (then no named state is reported as missing by code)."""
        chart = choose_chart(columns, rows)
        missing = missing_regions(question, rows, region) if scoped else []

        def with_reason(text: str) -> tuple[str, bool]:
            if not missing or says_reason(text, missing):
                return text, False
            return text + ("" if text.endswith(("。", "！", "？", "）")) else "。") + reason_sentence(missing), True

        def template(reason: str, **kw: Any) -> Presentation:
            text = template_conclusion(columns, rows, scoped=scoped)
            special = len(rows) == 1 and (any(v is None for v in rows[0]) or zero_single_row(rows))
            # the NULL and zero templates for regional roles already say the scope may be why
            text, reasoned = (text, False) if special else with_reason(text)
            added = scoped and bool(rows) and not special
            if added:
                text += SCOPE_NOTE
            return Presentation(chart, text, TEMPLATE, reason, scoped=scoped, scope_note_added=added,
                                missing_regions=missing, reason_added=reasoned, **kw)

        if not rows:
            return template("empty_result")
        if len(rows) == 1 and any(v is None for v in rows[0]):
            return template("null_single_row")
        if scoped and zero_single_row(rows):
            return template("zero_single_row_scoped")
        if self.llm is None:
            return template("no_llm")
        try:
            resp = self.llm.complete(build_messages(question, columns, rows, scoped=scoped, missing=missing))
        except LLMError as e:
            return template("llm_error", llm_text=str(e)[:200])
        text = (resp.text or "").strip()
        if not text:
            return template("empty_reply", response=resp)
        if len(text) > MAX_CONCLUSION_CHARS:
            return template("too_long", llm_text=text, response=resp)
        nc = numcheck.check(text, rows, question=question, shown=min(len(rows), MAX_PROMPT_ROWS))
        if not nc.ok:
            return template("numcheck", numcheck=nc, llm_text=text, response=resp)
        if echoes(text, rows) is not None:
            return template("echo", numcheck=nc, llm_text=text, response=resp)
        said = to_second_person(text, rows)
        if said is None:
            return template("first_person", numcheck=nc, llm_text=text, response=resp)
        added = scoped and not mentions_scope(said)
        final, reasoned = with_reason(said)
        return Presentation(chart, final + (SCOPE_NOTE if added else ""), LLM, None, nc, text, scoped, resp,
                            scope_note_added=added, missing_regions=missing, reason_added=reasoned, person_fixed=said != text)
