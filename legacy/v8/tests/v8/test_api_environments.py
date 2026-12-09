"""M1 环境实体 API：CRUD + 激活绑定（管理面，skills 端点同形状）。

凭据边界：API 返回永远是脱敏视图（auth.value → ``***``）——管理面是给人/
前端用的，不是给执行链用的；凭据唯一出口在 resolver（单元测试钉住 repr）。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from jagent.api import create_app
from jagent.wiring import build_app


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    app_obj = build_app(tmp_path)
    try:
        api = create_app(root=tmp_path, app=app_obj)
        with TestClient(api) as test_client:
            yield test_client
    finally:
        app_obj.close()


def _payload(env_id: str = "test_env", **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "env_id": env_id,
        "name": "测试环境",
        "base_url": "https://api.example.com",
        "auth": {"type": "bearer", "value": "sk-real-secret-token"},
        "headers": {"X-Channel": "qa"},
        "tls_allow_self_signed": False,
        "note": "示例",
    }
    payload.update(overrides)
    return payload


def test_list_on_fresh_app_is_empty(client: TestClient) -> None:
    """Given 还没建任何环境，When 列表，Then 空清单 + 无激活目标（不是 404）。"""
    response = client.get("/api/environments")
    assert response.status_code == 200
    assert response.json() == {"environments": [], "active": None}


def test_create_then_list_masks_credentials(client: TestClient) -> None:
    """Given 创建一个带 bearer 凭据的环境，When 列表，
    Then 档案字段齐全、auth.value 恒为 ``***``（凭据不出管理面）。"""
    created = client.post("/api/environments", json=_payload())
    assert created.status_code == 200
    listed = client.get("/api/environments").json()
    assert len(listed["environments"]) == 1
    row = listed["environments"][0]
    assert row["env_id"] == "test_env"
    assert row["base_url"] == "https://api.example.com"
    assert row["auth"] == {"type": "bearer", "value": "***"}
    assert row["status"] == "ok"
    assert "sk-real-secret-token" not in created.text


def test_create_conflict_returns_409(client: TestClient) -> None:
    """Given 同名环境已存在，When 再创建，Then 409 且给出去重指引。"""
    assert client.post("/api/environments", json=_payload()).status_code == 200
    response = client.post("/api/environments", json=_payload())
    assert response.status_code == 409


def test_create_invalid_payload_returns_400(client: TestClient) -> None:
    """Given 非法 base_url / 非法 env_id / 缺凭据，When 创建，
    Then 400 并带人话原因（管理面错误也是交付内容）。"""
    assert client.post("/api/environments", json=_payload(base_url="ftp://x")).status_code == 400
    assert client.post("/api/environments", json=_payload(env_id="Upper")).status_code == 400
    assert (
        client.post("/api/environments", json=_payload(auth={"type": "bearer", "value": ""})).status_code == 400
    )


def test_update_changes_fields_and_404_when_missing(client: TestClient) -> None:
    """Given 已存在的环境，When PUT 改名，Then 生效；PUT 不存在的 id 是 404。"""
    client.post("/api/environments", json=_payload())
    updated = client.put("/api/environments/test_env", json=_payload(name="改名后"))
    assert updated.status_code == 200
    row = client.get("/api/environments").json()["environments"][0]
    assert row["name"] == "改名后"
    assert client.put("/api/environments/ghost", json=_payload(env_id="ghost")).status_code == 404


def test_delete_is_soft_and_visible(client: TestClient) -> None:
    """Given 删除环境，When 列表，Then 档案还在（status=deleted，历史保留）；
    对已删环境激活被拒绝（400）。"""
    client.post("/api/environments", json=_payload())
    assert client.delete("/api/environments/test_env").status_code == 200
    row = client.get("/api/environments").json()["environments"][0]
    assert row["status"] == "deleted"
    assert client.post("/api/environments/test_env/activate").status_code == 400


def test_activate_deactivate_roundtrip(client: TestClient) -> None:
    """Given 激活/取消激活，When 操作后查列表，
    Then active 跟随；激活不存在的环境是 404。"""
    client.post("/api/environments", json=_payload())
    activated = client.post("/api/environments/test_env/activate")
    assert activated.status_code == 200
    assert client.get("/api/environments").json()["active"] == "test_env"
    assert client.post("/api/environments/deactivate").status_code == 200
    assert client.get("/api/environments").json()["active"] is None
    assert client.post("/api/environments/ghost/activate").status_code == 404
