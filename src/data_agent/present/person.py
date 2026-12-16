"""The conclusion speaks to the user: "你有权限查看", never "我有权限查看" (present-v7).

The prompt asks for the second person; this is the check in code. Where "我" can only mean the user's account (what it
may see), it is replaced by "你". Any other "我" is the model speaking about itself ("我无法判断"): there "你" would be
wrong, so the caller falls back to the template.
"""
from __future__ import annotations

import re
from typing import Any, Sequence

_I = r"(?<!自)(?:我们|咱们|我|本人)"                 # not "自我"
_ACCOUNT = re.compile(
    _I + r"(?=(?:的|这个)?(?:账号|账户|帐号|帐户|角色|权限)"
         r"|(?:目前|当前)?[所只仅也没不]?有?(?:有权|无权|权限)"
         r"|(?:目前|当前)?[所只仅也不]{0,2}(?:能够|能|可以|可|无法)(?:直接)?(?:查看|看到|看见|访问|查询|查到))")
_ANY = re.compile(_I)


def to_second_person(text: str, rows: Sequence[Sequence[Any]] = ()) -> str | None:
    """The text with the user addressed as "你"; None when a first person remains that must not be rewritten.
    Values quoted from the result keep their wording: they are data, not the model speaking."""
    quoted = [v for r in rows for v in r if isinstance(v, str) and _ANY.search(v) and v in text]
    if quoted:
        rest = text
        for v in sorted(quoted, key=len, reverse=True):
            rest = rest.replace(v, "\n")
        return None if _ANY.search(rest) else text
    out = _ACCOUNT.sub("你", text)
    return None if _ANY.search(out) else out
