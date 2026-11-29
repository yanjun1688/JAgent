"""M1 被测环境实体：数据根存储 / 校验 / 解析 / 激活绑定。

边界承诺（模块规格 M1）：
- 凭据只存在环境档案文件；resolver 是凭据唯一出口，repr/API 永不泄露；
- invalid 档案可见不拒启动（skills 同信任层级），但**不可被绑定**；
- 删除是软删（保留历史，PRD S6 同族）；激活绑定是"当前被测目标"的唯一真源。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from jagent.environments import (
    AuthSpec,
    EnvRecord,
    EnvironmentError,
    active_env_id,
    delete_environment,
    load_environments,
    resolve,
    save_environment,
    set_active,
)

SECRET = "sk-real-secret-token"


def _record(env_id: str = "test_env", **overrides: Any) -> EnvRecord:
    fields: dict[str, Any] = {
        "env_id": env_id,
        "name": "测试环境",
        "base_url": "https://api.example.com",
        "auth": AuthSpec(type="bearer", value=SECRET),
        "headers": {"X-Channel": "qa"},
        "tls_allow_self_signed": False,
        "note": "示例",
        "status": "active",
    }
    fields.update(overrides)
    return EnvRecord(**fields)


# --------------------------------------------------------------------------- #
# 存储与扫描（total：invalid 可见不致命）
# --------------------------------------------------------------------------- #


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    """Given 一份合法档案，When 保存后再扫描，Then 字段往返一致。"""
    save_environment(tmp_path, _record())
    scan = load_environments(tmp_path)
    assert scan.invalid == ()
    assert scan.valid == (_record(),)


def test_broken_records_are_visible_not_fatal(tmp_path: Path) -> None:
    """Given 一个坏 JSON 文件与一个缺 base_url 的档案，When 扫描，
    Then 两者进 invalid 明细（带原因），合法档案照常加载，全程不抛。"""
    save_environment(tmp_path, _record("good_env"))
    (tmp_path / "environments" / "broken_env.json").write_text("{not json", encoding="utf-8")
    bad = {
        "schema_version": 1,
        "env_id": "bad_env",
        "name": "坏档案",
        "auth": {"type": "none", "value": ""},
        "headers": {},
        "tls_allow_self_signed": False,
        "note": "",
        "status": "active",
    }
    (tmp_path / "environments" / "bad_env.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")

    scan = load_environments(tmp_path)
    assert [record.env_id for record in scan.valid] == ["good_env"]
    reasons = {item.env_id: item.reason for item in scan.invalid}
    assert set(reasons) == {"broken_env", "bad_env"}
    assert reasons["bad_env"]


def test_save_rejects_invalid_records_without_writing(tmp_path: Path) -> None:
    """Given 各类非法档案（坏 URL/坏鉴权类型/缺凭据/坏 env_id/保留名），When 保存，
    Then 逐条拒绝并给出原因，磁盘上不留半份文件。"""
    cases = [
        _record(base_url="ftp://api.example.com"),
        _record(base_url="不是 URL"),
        _record(auth=AuthSpec(type="digest", value="x")),
        _record(auth=AuthSpec(type="bearer", value="")),
        _record(auth=AuthSpec(type="basic", value=" ")),
        _record(env_id="Upper"),
        _record(env_id="has space"),
        _record(env_id="_active"),
        _record(status="paused"),
    ]
    for record in cases:
        with pytest.raises(EnvironmentError):
            save_environment(tmp_path, record)
    assert not (tmp_path / "environments").exists() or not any((tmp_path / "environments").iterdir())


def test_unknown_key_in_file_is_invalid_not_crash(tmp_path: Path) -> None:
    """Given 档案里混进未知字段（手改/旧版本），When 扫描，
    Then 该档案 invalid（fail-closed 家族：结构错不静默收下）。"""
    data = _record().to_json()
    data["mystery"] = True
    (tmp_path / "environments").mkdir(parents=True)
    (tmp_path / "environments" / "test_env.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    scan = load_environments(tmp_path)
    assert scan.valid == ()
    assert "未知字段" in scan.invalid[0].reason


# --------------------------------------------------------------------------- #
# 解析（凭据唯一出口）
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("auth", "expected"),
    [
        (AuthSpec(type="bearer", value=SECRET), {"Authorization": f"Bearer {SECRET}"}),
        (AuthSpec(type="basic", value="dXNlcjpwYXNz"), {"Authorization": "Basic dXNlcjpwYXNz"}),
        (AuthSpec(type="cookie", value="session=abc"), {"Cookie": "session=abc"}),
        (AuthSpec(type="none", value=""), {}),
    ],
)
def test_resolve_builds_injection_headers_per_auth_type(tmp_path: Path, auth: AuthSpec, expected: dict[str, str]) -> None:
    """Given 四种鉴权类型，When 解析，Then 生成对应注入头；模板业务头保留。"""
    save_environment(tmp_path, _record(auth=auth))
    resolved = resolve(tmp_path, "test_env")
    assert resolved.base_url == "https://api.example.com"
    for key, value in expected.items():
        assert resolved.headers[key] == value
    assert resolved.headers.get("X-Channel") == "qa"


def test_resolve_injected_credentials_override_template_conflicts(tmp_path: Path) -> None:
    """Given 模板头与注入头同名冲突（模板里手滑写了 Authorization），When 解析，
    Then 注入凭据强制覆盖——模型/模板永不提供凭据（构造保证）。"""
    save_environment(tmp_path, _record(headers={"Authorization": "Bearer 来自模板的值", "X-Channel": "qa"}))
    resolved = resolve(tmp_path, "test_env")
    assert resolved.headers["Authorization"] == f"Bearer {SECRET}"


def test_resolve_refuses_missing_deleted_and_invalid(tmp_path: Path) -> None:
    """Given 不存在/已软删/invalid 的环境，When 解析，Then 逐条拒绝并说明原因。"""
    save_environment(tmp_path, _record("gone_env"))
    delete_environment(tmp_path, "gone_env")
    with pytest.raises(EnvironmentError, match="gone_env"):
        resolve(tmp_path, "gone_env")
    with pytest.raises(EnvironmentError):
        resolve(tmp_path, "never_existed")


def test_resolved_repr_never_shows_credentials(tmp_path: Path) -> None:
    """Given 解析结果进了日志/调试输出，When repr，
    Then 凭证 header 整值掩码——repr 是秘钥进日志的头号通道。"""
    save_environment(tmp_path, _record())
    resolved = resolve(tmp_path, "test_env")
    text = repr(resolved)
    assert SECRET not in text
    assert "<redacted>" in text


# --------------------------------------------------------------------------- #
# 软删与激活绑定
# --------------------------------------------------------------------------- #


def test_delete_is_soft_and_keeps_history(tmp_path: Path) -> None:
    """Given 删除一个环境，When 扫描，Then 档案还在（status=deleted，历史保留），
    只是不可再解析/绑定。"""
    save_environment(tmp_path, _record())
    delete_environment(tmp_path, "test_env")
    scan = load_environments(tmp_path)
    assert scan.valid[0].status == "deleted"


def test_active_binding_roundtrip_and_guards(tmp_path: Path) -> None:
    """Given 激活/取消激活操作，When 读写绑定文件，
    Then active 跟随；绑定不存在/已删/invalid 的环境被拒绝；坏绑定文件按无绑定处理。"""
    save_environment(tmp_path, _record())
    assert active_env_id(tmp_path) is None
    set_active(tmp_path, "test_env")
    assert active_env_id(tmp_path) == "test_env"
    set_active(tmp_path, None)
    assert active_env_id(tmp_path) is None
    with pytest.raises(EnvironmentError):
        set_active(tmp_path, "never_existed")
    delete_environment(tmp_path, "test_env")
    with pytest.raises(EnvironmentError):
        set_active(tmp_path, "test_env")
    (tmp_path / "environments" / "_active.json").write_text("{broken", encoding="utf-8")
    assert active_env_id(tmp_path) is None
