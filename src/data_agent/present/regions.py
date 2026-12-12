"""States a question names, and which of them a regional account cannot see (present-v6).

The conclusion must say "可能是权限范围所致" when the user names a state outside the account's scope and the result
holds no data for it. Names come from the fixed table below, never from the data or from free text of the question.
"""
from __future__ import annotations

import decimal
import re
import unicodedata
from typing import Any, Sequence

# code -> names as they appear in questions. 帕拉 / 马托格罗索 / 里约 are parts of longer names: longest match wins.
STATES: dict[str, tuple[str, ...]] = {
    "AC": ("阿克里", "acre"), "AL": ("阿拉戈斯", "alagoas"), "AP": ("阿马帕", "amapa"),
    "AM": ("亚马孙州", "亚马逊州", "amazonas"), "BA": ("巴伊亚", "bahia"), "CE": ("塞阿拉", "ceara"),
    "DF": ("联邦区", "巴西利亚", "distrito federal", "brasilia"), "ES": ("圣埃斯皮里图", "espirito santo"),
    "GO": ("戈亚斯", "goias"), "MA": ("马拉尼昂", "maranhao"), "MT": ("马托格罗索", "mato grosso"),
    "MS": ("南马托格罗索", "mato grosso do sul"), "MG": ("米纳斯吉拉斯", "米纳斯", "minas gerais"),
    "PA": ("帕拉州",), "PB": ("帕拉伊巴", "paraiba"), "PR": ("巴拉那", "parana"),
    "PE": ("伯南布哥", "pernambuco"), "PI": ("皮奥伊", "piaui"), "RJ": ("里约热内卢", "里约", "rio de janeiro"),
    "RN": ("北里奥格兰德", "rio grande do norte"), "RS": ("南里奥格兰德", "rio grande do sul"),
    "RO": ("朗多尼亚", "rondonia"), "RR": ("罗赖马", "roraima"), "SC": ("圣卡塔琳娜", "santa catarina"),
    "SP": ("圣保罗", "sao paulo"), "SE": ("塞尔希培", "sergipe"), "TO": ("托坎廷斯", "tocantins"),
}
# codes that are also ordinary upper-case words: only counted when 州 follows
_WORDS = frozenset({"AC", "AL", "AM", "AP", "ES", "GO", "MA", "MS", "PA", "PI", "PR", "SE", "TO"})
_NAME_CODE = {name: code for code, names in STATES.items() for name in names}
_TOKEN = re.compile(
    "|".join([re.escape(n) if not n.isascii() else rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])"
              for n in sorted(_NAME_CODE, key=len, reverse=True)]
             + [r"(?<![a-z0-9_])(?:" + "|".join(c.lower() for c in STATES) + r")(?![a-z0-9_])"]))
_EXCLUDED = re.compile(r"(除了?|除去|不含|不包括|不包含|排除|去掉)\s*$")      # "除了 RJ 以外": not asked for
_LOWER_OK = frozenset({"SP", "RJ", "MG"})                                 # "rj 有多少订单" is common typing
_NUM = (int, float, decimal.Decimal)

REASON = "可能是权限范围所致"
# a hedged cause ("可能是权限范围所致", "可能不在你的权限范围内"); "可能仅包含你有权限查看的地区" is only the scope
_SAYS_REASON = re.compile(r"可能(?!只|仅)[^。；]*权限")


def _fold(s: str) -> str:
    """Lower case without accents, same length as the input (so positions carry over)."""
    return "".join((unicodedata.normalize("NFD", c)[0].lower() or c)[0] for c in s)


def mentioned(text: str) -> dict[str, str]:
    """code -> the name used, in order of appearance."""
    out: dict[str, str] = {}
    low = _fold(text)
    for m in _TOKEN.finditer(low):
        raw = text[m.start():m.end()]
        code = _NAME_CODE.get(m.group())
        if code is None:
            code = m.group().upper()
            if raw != code and not (code in _LOWER_OK and raw == code.lower()):
                continue
            if code in _WORDS and not low[m.end():].lstrip().startswith("州"):
                continue
            raw = code
        if _EXCLUDED.search(low[:m.start()]):
            continue
        out.setdefault(code, raw)
    return out


def _has_data(code: str, rows: Sequence[Sequence[Any]]) -> bool:
    """Some row names the state and carries data: a row like ('RJ', 0) or ('RJ', NULL) does not count."""
    names = {code.lower(), *STATES[code]}
    for row in rows:
        if any(isinstance(v, str) and _fold(v.strip()) in names for v in row):
            rest = [v for v in row if v is None or isinstance(v, _NUM)]
            if not rest or any(v for v in rest):
                return True
    return False


def missing_regions(question: str, rows: Sequence[Sequence[Any]], region: str | None) -> list[str]:
    """Names of the states the question asks for that lie outside `region` and have no data in the result.
    region: the only state the account sees, or None when the result was not cut to one state."""
    if region is None:
        return []
    return [name for code, name in mentioned(question).items() if code != region and not _has_data(code, rows)]


def says_reason(text: str, missing: Sequence[str]) -> bool:
    """The text names every missing state and gives the scope as the possible reason."""
    said = mentioned(text)
    return (all(code in said for name in missing for code in mentioned(name + "州") or {name: name})
            and _SAYS_REASON.search(text) is not None)


def reason_sentence(missing: Sequence[str]) -> str:
    return f"结果中没有 {'、'.join(missing)} 的数据，{REASON}。"


def prompt_sentence(missing: Sequence[str]) -> str:
    """Fixed instruction for the conclusion model; the names come from STATES, so nothing free-form enters."""
    names = "、".join(missing)
    return (f"用户问到了 {names}，但结果中没有 {names} 的数据。结论中必须写明\"结果中没有 {names} 的数据，"
            f"{REASON}\"，不要说 {names} 的数值是 0，也不要说那里没有发生。")
