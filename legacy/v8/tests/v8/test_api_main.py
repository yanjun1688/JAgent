"""启动面诊断：模型探测原因 + 缺键清单（不发起网络请求）。"""

from __future__ import annotations

from jagent.api.__main__ import _missing_model_keys, _probe


class _OkModel:
    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0) -> object:
        return object()


class _BadModel:
    def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0) -> object:
        raise RuntimeError("401 invalid api key")


def test_probe_reports_success() -> None:
    ok, reason = _probe(_OkModel())
    assert ok is True
    assert reason == ""


def test_probe_reports_the_failure_reason() -> None:
    ok, reason = _probe(_BadModel())
    assert ok is False
    assert "RuntimeError" in reason
    assert "401" in reason


def test_missing_model_keys_are_named() -> None:
    assert _missing_model_keys({}) == ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL_NAME"]


def test_missing_model_keys_accepts_the_llm_alias() -> None:
    env = {"LLM_BASE_URL": "https://x", "LLM_API_KEY": "k", "LLM_MODEL_NAME": "m"}
    assert _missing_model_keys(env) == []


def test_missing_model_keys_accepts_the_jagent_alias() -> None:
    env = {"JAGENT_LLM_BASE_URL": "https://x", "JAGENT_LLM_API_KEY": "k", "JAGENT_LLM_MODEL": "m"}
    assert _missing_model_keys(env) == []
