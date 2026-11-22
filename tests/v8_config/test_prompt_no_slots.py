"""收尾提示词契约（thin-delivery wave S4）。

事实块由系统渲染后会拼在解读前面，提示词就不该再教模型写 ``[[...]]``：
教了它就会写，写了就会被清洗——用户看到的解读少一句，且原因不可见。

这条测试是机械的：提示词里出现槽位语法就算违约。
"""

from __future__ import annotations

from pathlib import Path

import jagent

PROMPTS = Path(jagent.__file__).resolve().parent / "config" / "prompts"


def test_reporter_prompt_does_not_teach_slot_syntax() -> None:
    text = (PROMPTS / "reporter.md").read_text(encoding="utf-8")

    assert "[[" not in text, "收尾提示词不得再教槽位语法（事实块已经在前面）"
    assert "事实块" in text, "要告诉模型：事实由系统给"
    assert "解读" in text, "要告诉模型：它只写解读"


def test_reporter_prompt_tells_the_model_not_to_restate_the_verdict() -> None:
    text = (PROMPTS / "reporter.md").read_text(encoding="utf-8")

    assert "判定" in text or "完成" in text, "要明确：判定不用它复述"


def test_propose_prompt_does_not_teach_slot_syntax() -> None:
    text = (PROMPTS / "propose.md").read_text(encoding="utf-8")

    assert "[[" not in text, "建议提示词不得再教槽位语法（数字按证据照抄）"
    assert "证据" in text, "要告诉模型：依据来自证据块"
