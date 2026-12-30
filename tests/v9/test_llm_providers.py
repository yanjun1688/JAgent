"""BYO-LLM 模型中心测试：CRUD、密钥脱敏、连通性探测、热切换与 HTTP 路由。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jagent.pes.llm_providers import LlmProviderStore
from jagent.pes.ports import ModelReply
from jagent.pes.wiring import build_pes, create_app


class _FakeModel:
    def __init__(self, *, reply: str = "OK", fail_with: str = "") -> None:
        self._reply = reply
        self._fail_with = fail_with

    def complete(self, **kwargs: Any) -> ModelReply:
        if self._fail_with:
            raise RuntimeError(self._fail_with)
        return ModelReply(text=self._reply, tokens_in=3, tokens_out=1)


def test_provider_store_crud_and_masking(tmp_path: Path) -> None:
    store = LlmProviderStore(tmp_path / "providers.json")
    secret = "sk-super-secret-value-9876"
    created = store.upsert(
        {
            "name": "DeepSeek Prod",
            "provider_type": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": secret,
            "model": "deepseek-chat",
        }
    )
    pub = created.to_public_dict()
    assert pub["has_key"] is True
    assert secret not in str(pub)
    assert pub["key_hint"].endswith("9876")
    assert pub["is_default"] is True

    second = store.upsert(
        {
            "name": "OpenAI Backup",
            "provider_type": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-openai-12345678",
            "model": "gpt-4o-mini",
            "is_default": False,
        }
    )
    assert store.get_default() is not None
    assert store.get_default().id == created.id  # type: ignore[union-attr]

    store.set_default(second.id)
    assert store.get_default().id == second.id  # type: ignore[union-attr]

    # Updating without api_key preserves existing key
    updated = store.upsert(
        {
            "id": second.id,
            "provider_type": "openai",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4.1-mini",
        }
    )
    assert updated.api_key == "sk-openai-12345678"

    store.delete(second.id)
    assert store.get_default().id == created.id  # type: ignore[union-attr]


def test_seed_from_env_once(tmp_path: Path) -> None:
    store = LlmProviderStore(tmp_path / "providers.json")
    seeded = store.seed_from_env(
        {
            "LLM_API_KEY": "sk-env-key-123456",
            "LLM_BASE_URL": "https://api.deepseek.com/v1",
            "LLM_MODEL_NAME": "deepseek-chat",
        }
    )
    assert seeded is not None
    assert seeded.model == "deepseek-chat"
    assert store.seed_from_env({"LLM_API_KEY": "sk-other"}) is None


def test_test_provider_redacts_secret(tmp_path: Path, monkeypatch: Any) -> None:
    store = LlmProviderStore(tmp_path / "providers.json")
    secret = "sk-leak-check-abcdef"
    entry = store.upsert(
        {
            "provider_type": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": secret,
            "model": "gpt-4o-mini",
        }
    )

    monkeypatch.setattr(store, "build_model", lambda pid=None: (_FakeModel(reply="OK"), "gpt-4o-mini"))
    ok_res = store.test_provider(entry.id)
    assert ok_res["ok"] is True
    assert ok_res["reply_excerpt"] == "OK"

    monkeypatch.setattr(
        store,
        "build_model",
        lambda pid=None: (_FakeModel(fail_with=f"401 Unauthorized for {secret}"), "gpt-4o-mini"),
    )
    err_res = store.test_provider(entry.id)
    assert err_res["ok"] is False
    assert secret not in err_res["error"]
    assert "***" in err_res["error"]


def test_llm_provider_http_routes_hot_swap(tmp_path: Path) -> None:
    pes = build_pes(tmp_path / "ws")
    api = create_app(pes)
    client = TestClient(api)

    r0 = client.get("/api/llm-providers")
    assert r0.status_code == 200
    assert isinstance(r0.json()["providers"], list)

    r1 = client.post(
        "/api/llm-providers",
        json={
            "name": "Local Ollama",
            "provider_type": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5:14b",
            "is_default": True,
        },
    )
    assert r1.status_code == 200
    pid = r1.json()["id"]
    assert pes.model_name == "qwen2.5:14b"

    r2 = client.post(
        "/api/llm-providers",
        json={
            "name": "DeepSeek",
            "provider_type": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-ds-99999999",
            "model": "deepseek-chat",
            "is_default": False,
        },
    )
    assert r2.status_code == 200
    pid2 = r2.json()["id"]

    r_swap = client.post(f"/api/llm-providers/{pid2}/default")
    assert r_swap.status_code == 200
    assert pes.model_name == "deepseek-chat"

    r_del = client.delete(f"/api/llm-providers/{pid}")
    assert r_del.status_code == 200
