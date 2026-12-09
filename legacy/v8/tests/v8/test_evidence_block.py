"""证据事实块（advice/unified wave D2）。

BDD：
1. 默认只显示计划声明的字段——没声明的观测（可能是密钥）不进气泡；
2. 「展开全部观测」开关打开时才显示全部；
3. 「未取到」在第一行：用户先看到缺什么；
4. 长值截断并注明；
5. 失败步骤照样列出（状态就是事实）；
6. 没有证据时如实说"没有取数"，不留空白。
"""

from __future__ import annotations

from jagent.app.evidence_block import NO_EVIDENCE, render_evidence
from jagent.contracts import EvidenceBundle, EvidenceItem, EvidenceReq


def _bundle() -> EvidenceBundle:
    return EvidenceBundle(
        run_id="run_1",
        items=(
            EvidenceItem(
                step_id="step_1",
                seq=12,
                status="ok",
                observations={"price": "17.19", "pe": "12.3", "api_key": "sk-secret"},
                truncated=(),
                artifact_ids=(),
            ),
            EvidenceItem(
                step_id="step_2",
                seq=15,
                status="failed",
                observations={"stderr": "connection reset"},
                truncated=(),
                artifact_ids=(),
            ),
        ),
    )


def _requires() -> tuple[EvidenceReq, ...]:
    return (EvidenceReq(step_id="step_1", field="price"), EvidenceReq(step_id="step_1", field="pe"))


def test_only_declared_fields_are_shown_by_default() -> None:
    text = render_evidence(_bundle(), _requires())

    assert "price = 17.19" in text and "pe = 12.3" in text
    assert "sk-secret" not in text, "没声明的观测不得进气泡（可能是密钥）"
    assert "connection reset" not in text, "没声明要看的 stderr 也不显示"


def test_expand_shows_every_observation() -> None:
    text = render_evidence(_bundle(), _requires(), expand=True)

    assert "api_key = sk-secret" in text
    assert "connection reset" in text


def test_missing_is_the_first_line() -> None:
    missing = (EvidenceReq(step_id="step_3", field="roe"),)
    text = render_evidence(_bundle(), _requires(), missing)

    lines = text.splitlines()
    assert lines[0] == "【事实】"
    assert lines[1].startswith("未取到：step_3.roe")


def test_long_values_are_truncated() -> None:
    evidence = EvidenceBundle(
        run_id="r",
        items=(
            EvidenceItem(
                step_id="s1",
                seq=1,
                status="ok",
                observations={"data": "x" * 2000},
                truncated=(),
                artifact_ids=(),
            ),
        ),
    )
    text = render_evidence(evidence, (EvidenceReq(step_id="s1", field="data"),), value_chars=100)

    assert "…（截断）" in text
    assert len(text) < 500


def test_failed_step_is_still_listed() -> None:
    text = render_evidence(_bundle(), _requires())

    assert "step_2 · failed" in text


def test_no_evidence_says_so() -> None:
    text = render_evidence(None, ())

    assert NO_EVIDENCE in text


def test_declared_field_that_is_absent_is_marked_inline() -> None:
    text = render_evidence(_bundle(), (EvidenceReq(step_id="step_1", field="roe"),))

    assert "roe = （未取到）" in text
