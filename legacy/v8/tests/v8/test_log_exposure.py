"""D-064/PR2-1：日志出口的最小暴露面与统一脱敏（D-040 能力不回退）。

背景：模型调用把完整 prompt/reply 记进日志详情块供排障（用户裁决 D-040），
但脱敏只做在产物库那一侧，日志与错误字段原样外泄；而且 CORS 通配符让
任意网页都能跨域读本机日志。修法是收紧真实暴露面（同源 UI 不需要 CORS）
并在日志的唯一格式化点统一脱敏，而不是删掉用户要看的全文。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.contracts import EventType
from jagent import logsupport
from jagent.harness.fold import World
from jagent.harness.observability import ObservationModel
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer
from jagent.wiring import build_app


def test_log_formatting_redacts_secrets_in_fields_and_details(caplog: pytest.LogCaptureFixture) -> None:
    """Given 日志字段和详情块里带密钥，When 统一格式化，
    Then 最终日志文本不含密钥原文，且保留脱敏标记。"""

    with caplog.at_level(logging.INFO, logger="jagent.chain"):
        logsupport.event(
            "probe",
            detail=logsupport.blocks(("prompt", 'api_key = "abc def"')),
            token="Bearer xyz12345",
        )

    text = caplog.text
    assert "<redacted>" in text
    assert "abc def" not in text
    assert "xyz12345" not in text


def test_logs_are_not_exposed_to_cross_origin_readers(tmp_path: Path) -> None:
    """Given 内置 UI 与 API 同源，When 外部站点请求日志端点，
    Then 不返回允许跨域读取的响应头。"""

    app_obj = build_app(tmp_path)
    try:
        api = create_app(root=tmp_path, app=app_obj)
        with TestClient(api) as client:
            response = client.get("/api/logs", headers={"Origin": "https://evil.example"})
            assert response.status_code == 200
            assert response.headers.get("access-control-allow-origin") != "*"
    finally:
        app_obj.close()


def test_failed_model_call_error_payload_is_redacted(tmp_path: Path) -> None:
    """Given 模型异常文本里带密钥，When 失败调用落 model.called，
    Then 事件里的 error 字段已脱敏；原异常仍照常上抛。"""

    class BoomModel:
        name = "boom"

        def complete(self, *, system: str, prompt: str, temperature: float = 0.0):
            raise RuntimeError('api_key = "abc def" 连接失败')

    store = EventStore(tmp_path / "events.db")
    writer = Writer(store, World(), "s_redact")
    view = ObservationModel(BoomModel(), purpose="router", writer=writer, artifacts=None)

    with pytest.raises(RuntimeError):
        view.complete(system="sys", prompt="用户原文", temperature=0.0)

    calls = [event.payload for event in store.read() if event.type is EventType.MODEL_CALLED]
    assert len(calls) == 1
    assert "<redacted>" in calls[0]["error"]
    assert "abc def" not in calls[0]["error"]

    store.close()
