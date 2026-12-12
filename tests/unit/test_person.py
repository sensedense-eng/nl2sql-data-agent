"""The conclusion addresses the user as 你; a first person is rewritten or replaced by the template (present-v7)."""
from __future__ import annotations

import pytest

from data_agent.llm.client import FakeLLM
from data_agent.present.conclude import (EMPTY_SCOPED, NULL_SCOPED, SCOPE_NOTE, SCOPE_PROMPT, ZERO_SCOPED, Presenter,
                                         build_messages)
from data_agent.present.person import to_second_person

COLS, ROWS = ["state", "n"], [("SP", 41746)]


@pytest.mark.parametrize("said,want", [
    # the two wordings found in the stored runs
    ("以上结果仅包含我有权限查看的地区的数据。", "以上结果仅包含你有权限查看的地区的数据。"),
    ("以上仅基于我有权限查看的地区数据。", "以上仅基于你有权限查看的地区数据。"),
    ("我能看到的地区共 5 单。", "你能看到的地区共 5 单。"),
    ("我只能查看部分地区。", "你只能查看部分地区。"),
    ("我所能看到的数据中为 5。", "你所能看到的数据中为 5。"),
    ("我可以看到的数据中为 5。", "你可以看到的数据中为 5。"),
    ("我可查看的地区为 5。", "你可查看的地区为 5。"),
    ("我无法查看 RJ 的数据。", "你无法查看 RJ 的数据。"),
    ("我没有权限查看 RJ。", "你没有权限查看 RJ。"),
    ("我无权查看 RJ。", "你无权查看 RJ。"),
    ("RJ 可能不在我的权限范围内。", "RJ 可能不在你的权限范围内。"),
    ("我的账号只包含 SP。", "你的账号只包含 SP。"),
    ("我们有权限查看的地区为 5。", "你有权限查看的地区为 5。"),
    ("本人有权限查看的地区为 5。", "你有权限查看的地区为 5。"),
    ("仅含我有权限查看的地区，我的账号看不到 RJ。", "仅含你有权限查看的地区，你的账号看不到 RJ。"),
    # nothing to change
    ("以上结果仅包含你有权限查看的地区的数据。", "以上结果仅包含你有权限查看的地区的数据。"),
    ("SP 为 5，属于自我提升类。", "SP 为 5，属于自我提升类。"),
    # the model speaks about itself: 你 would be wrong
    ("我认为 SP 最多。", None),
    ("我无法判断原因。", None),
    ("我有权限查看的地区中，我认为 SP 最多。", None),
])
def test_to_second_person(said, want):
    assert to_second_person(said) == want


def test_values_from_the_result_are_not_rewritten():
    rows = [("我的账号", 5)]
    assert to_second_person("「我的账号」为 5。", rows) == "「我的账号」为 5。"
    assert to_second_person("「我的账号」为 5，我有权限查看。", rows) is None


def test_presenter_rewrites_and_records_it():
    said = "SP 有 41746 个订单。以上结果仅包含我有权限查看的地区的数据。"
    p = Presenter(FakeLLM([said])).present("SP 有多少订单？", COLS, ROWS, scoped=True, region="SP")
    assert p.conclusion == said.replace("我", "你") and p.source == "llm"
    assert p.person_fixed and p.as_dict()["person_fixed"] and p.llm_text == said and not p.scope_note_added


def test_presenter_keeps_a_correct_reply():
    said = "SP 有 41746 个订单。以上结果仅包含你有权限查看的地区的数据。"
    p = Presenter(FakeLLM([said])).present("SP 有多少订单？", COLS, ROWS, scoped=True, region="SP")
    assert p.conclusion == said and not p.person_fixed


@pytest.mark.parametrize("scoped", [True, False])
def test_presenter_falls_back_when_the_model_speaks_about_itself(scoped):
    p = Presenter(FakeLLM(["我认为 SP 有 41746 个订单。"])).present("订单数", COLS, ROWS, scoped=scoped)
    assert (p.source, p.fallback_reason) == ("template", "first_person")
    assert "我" not in p.conclusion and p.conclusion.endswith(SCOPE_NOTE) is scoped


def test_the_reason_for_a_missing_region_is_recognised_after_the_rewrite():
    said = "SP 有 41746 个订单；结果中没有 RJ 的数据，可能不在我的权限范围内。"
    p = Presenter(FakeLLM([said])).present("SP 和 RJ 各有多少订单？", COLS, ROWS, scoped=True, region="SP")
    assert p.conclusion == said.replace("我", "你") and not p.reason_added


def test_prompts_ask_for_the_second_person():
    system, user = (m["content"] for m in build_messages("q", COLS, ROWS, scoped=True))
    assert '称呼用户用"你"' in system and "以上结果仅包含你有权限查看的地区的数据" in user and '"你"指用户' in SCOPE_PROMPT
    assert "称呼用户" in build_messages("q", COLS, ROWS)[0]["content"]


def test_fixed_texts_have_no_first_person():
    for t in (SCOPE_NOTE, EMPTY_SCOPED, NULL_SCOPED, ZERO_SCOPED):
        assert "我" not in t
