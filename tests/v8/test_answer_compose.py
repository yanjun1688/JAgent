"""统一回答组装（advice/unified wave D1）。

BDD：用户看到的一次回答，只有两个来源——代码写的事实、模型写的解读。
本文件只测"组装"本身，不测事实怎么来、解读怎么来。

1. 两半都有：事实在前、空行、解读在后；
2. 只有事实（模型没给出话）：回答仍然成立；
3. 只有解读（闲聊 reply，没有事实）：回答仍然成立；
4. 两半都空：text 为空，调用方必须自己兜底（不伪造内容）；
5. fallback 只表达"模型没给出话"，不改变正文。
"""

from __future__ import annotations

from jagent.app.answer import compose_answer


def test_both_halves_are_separated_by_a_blank_line() -> None:
    answer = compose_answer("【事实】\n1. s1 · 通过", "这是解读。")

    assert answer.text == "【事实】\n1. s1 · 通过\n\n这是解读。"
    assert answer.facts.startswith("【事实】")
    assert answer.interpretation == "这是解读。"


def test_facts_only_still_makes_a_valid_answer() -> None:
    answer = compose_answer("【事实】\n1. s1 · 通过", "")

    assert answer.text == "【事实】\n1. s1 · 通过"
    assert answer.interpretation == ""


def test_interpretation_only_is_fine_for_chat() -> None:
    answer = compose_answer("", "你好，我可以帮你读文件。")

    assert answer.text == "你好，我可以帮你读文件。"
    assert answer.facts == ""


def test_empty_inputs_do_not_fabricate_anything() -> None:
    answer = compose_answer("", "")

    assert answer.text == ""
    assert answer.facts == "" and answer.interpretation == ""


def test_fallback_does_not_change_the_text() -> None:
    answer = compose_answer("【事实】", "", fallback={"bool": True, "reason": "model_unavailable"})

    assert answer.text == "【事实】"
    assert answer.fallback == {"bool": True, "reason": "model_unavailable"}


def test_whitespace_is_trimmed_on_both_halves() -> None:
    answer = compose_answer("  事实  \n", "\n 解读 \n")

    assert answer.text == "事实\n\n解读"
    assert answer.facts == "事实"
    assert answer.interpretation == "解读"
