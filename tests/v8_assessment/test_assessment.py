"""按标准文档判定：有标准才判，没标准就明说判不了。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jagent.agent.model import ModelCallFailed, ScriptedModel
from jagent.assessment import assess, evidence_text, load_assessment
from jagent.standards_doc import save_doc
from jagent.testplatform.designer import ModelQuotaExceededError

EVENTS = [
    {
        "type": "step.finished",
        "payload": {
            "step_id": "step_1",
            "status": "ok",
            "observations": {"method": "GET", "path": "/api/v1/orders", "status": 500, "body": '{"error":"boom"}'},
        },
    }
]


class _ExplodingModel:
    def complete(self, **kwargs):  # pragma: no cover - 只应被误调用
        raise AssertionError("没有标准文档时不应调用模型")


def test_without_documents_no_model_call_and_undecidable(tmp_path: Path) -> None:
    result = assess(tmp_path, EVENTS, "run_1", _ExplodingModel())

    assert result["found_docs"] is False
    assert result["overall"] == "undecidable"
    assert result["verdicts"] == []
    assert "没有判定标准文档" in result["summary"]


def test_with_documents_the_model_judges_and_result_is_stored(tmp_path: Path) -> None:
    save_doc(tmp_path, "orders", "# 订单\n\n订单详情必须返回 200。\n")
    reply = json.dumps(
        {
            "summary": "订单详情不通过",
            "verdicts": [
                {
                    "document": "orders",
                    "expectation": "订单详情必须返回 200",
                    "outcome": "fail",
                    "reason": "实际返回 500",
                    "evidence": "step_1 status=500",
                }
            ],
        }
    )
    model = ScriptedModel([reply])

    result = assess(tmp_path, EVENTS, "run_1", model)

    assert result["found_docs"] is True
    assert result["overall"] == "fail"
    assert result["verdicts"][0]["outcome"] == "fail"
    assert result["verdicts"][0]["document"] == "orders"
    stored = load_assessment(tmp_path, "run_1")
    assert stored is not None and stored["overall"] == "fail"


def test_unknown_outcome_falls_back_to_undecidable(tmp_path: Path) -> None:
    save_doc(tmp_path, "orders", "# 订单\n\n订单详情必须返回 200。\n")
    reply = json.dumps(
        {
            "summary": "",
            "verdicts": [{"document": "orders", "expectation": "x", "outcome": "maybe", "reason": "", "evidence": ""}],
        }
    )

    result = assess(tmp_path, EVENTS, "run_1", ScriptedModel([reply]))

    assert result["verdicts"][0]["outcome"] == "undecidable"
    assert result["overall"] == "undecidable"


def test_quota_exhaustion_stops_instead_of_falling_back(tmp_path: Path) -> None:
    save_doc(tmp_path, "orders", "# 订单\n\n订单详情必须返回 200。\n")

    class _QuotaModel:
        def complete(self, **kwargs):
            raise ModelCallFailed("quota", status_code=429, body="insufficient quota")

    with pytest.raises(ModelQuotaExceededError):
        assess(tmp_path, EVENTS, "run_1", _QuotaModel())


def test_evidence_is_bounded_and_readable() -> None:
    text = evidence_text(EVENTS)

    assert "step_1" in text
    assert "status=500" in text
    assert "GET /api/v1/orders" not in text  # 证据按字段分开，不拼成一句
    assert "method=GET" in text and "path=/api/v1/orders" in text
