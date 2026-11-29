"""JAgent · 被测环境实体（M1，PRD 原则 7：一份部署，多被测目标）。

环境 = 被测目标的指向档案（地址 + 鉴权 + 业务头模板 + TLS 策略）。
存储在 ``<数据根>/environments/<env_id>.json``（skills 同纪律：运行期用户
内容放数据根，不放包内配置）。本模块是环境档案的唯一事实源：

* **存储**：单文件单环境 + ``_active.json`` 绑定文件（"当前被测目标"唯一真源）；
* **扫描**：total 解析——坏 JSON / 未知字段 / 版本不符进 ``invalid`` 明细
  可见不拒启动（skills/memory 同信任层级）；但 **invalid 环境不可被绑定**；
* **解析**：``resolve`` 是凭据的唯一出口——把 auth 类型翻译成注入头，注入
  头强制覆盖模板同名头（凭据只由档案提供，模型/模板永不提供）；
* **脱敏**：API 用 :func:`masked_view`（auth 值恒 ``***``）；``ResolvedEnvironment``
  的 repr 走 logsupport 凭证 header 掩码——repr 是凭据进日志的头号通道。

删除是软删（status=deleted，保留历史，PRD S6 同族）；绑定/档案变更的生效
语义由消费方（M2 工具装配）承载，本模块只管数据与校验。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import logsupport
from .logsupport import redact_headers

ENVIRONMENTS_SCHEMA_VERSION = 1

#: 环境名的唯一合法形状（防路径逃逸：``..``、分隔符、大小写陷阱全挡；skills 同纪律）。
ENV_ID_RE = re.compile(r"^[a-z0-9_-]+$")

#: 绑定文件名；``_`` 前缀是保留名空间（不参与环境扫描）。
_ACTIVE_FILE = "_active.json"

AUTH_TYPES: tuple[str, ...] = ("none", "bearer", "basic", "cookie")

_STATUS_ACTIVE = "active"
_STATUS_DELETED = "deleted"

_EXPECTED_KEYS = frozenset(
    {"schema_version", "env_id", "name", "base_url", "auth", "headers", "tls_allow_self_signed", "note", "status"}
)


class EnvironmentError(RuntimeError):
    """环境档案管理失败（管理面操作，消息给人读）。"""


@dataclass(frozen=True)
class AuthSpec:
    """鉴权方式与凭据。``value`` 只存档案、只经 resolver 出口，永不进事件/日志。

    ``bearer`` = token 本体；``basic`` = base64("user:pass") 编码串；
    ``cookie`` = Cookie 头值本体；``none`` = 无鉴权（value 必空）。
    """

    type: str = "none"
    value: str = ""


@dataclass(frozen=True)
class EnvRecord:
    """一份环境档案。``env_id`` 是唯一权威（文件名与它不一致 = invalid）。"""

    env_id: str
    name: str
    base_url: str
    auth: AuthSpec = AuthSpec()
    headers: Mapping[str, str] = field(default_factory=dict)
    tls_allow_self_signed: bool = False
    note: str = ""
    status: str = _STATUS_ACTIVE
    schema_version: int = ENVIRONMENTS_SCHEMA_VERSION

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "env_id": self.env_id,
            "name": self.name,
            "base_url": self.base_url,
            "auth": {"type": self.auth.type, "value": self.auth.value},
            "headers": dict(self.headers),
            "tls_allow_self_signed": self.tls_allow_self_signed,
            "note": self.note,
            "status": self.status,
        }


@dataclass(frozen=True)
class ResolvedEnvironment:
    """解析结果：执行链消费的形状。``headers`` **含注入凭据**——repr/API 永不直出，
    消费方（M2 工具）只在进程内用它构造请求。"""

    env_id: str
    base_url: str
    headers: Mapping[str, str]
    tls_allow_self_signed: bool

    def __repr__(self) -> str:
        # 凭证 header 整值掩码：日志/调试输出里出现凭据原文就是事故。
        return (
            f"ResolvedEnvironment(env_id={self.env_id!r}, base_url={self.base_url!r}, "
            f"headers={redact_headers(self.headers)}, tls_allow_self_signed={self.tls_allow_self_signed})"
        )


@dataclass(frozen=True)
class InvalidEnvironment:
    """一个无效档案及原因：不可绑定、不可解析，但必须可见（API 展示）。"""

    env_id: str
    reason: str


@dataclass(frozen=True)
class EnvironmentsScan:
    valid: tuple[EnvRecord, ...]
    invalid: tuple[InvalidEnvironment, ...]


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #


def _validate(record: EnvRecord) -> list[str]:
    """档案合法性：保存前全查，逐条给原因（管理面错误是交付内容）。"""
    reasons: list[str] = []
    if not ENV_ID_RE.match(record.env_id):
        reasons.append(f"env_id 不合规（限小写字母/数字/下划线/连字符）：{record.env_id!r}")
    if record.env_id.startswith("_"):
        reasons.append(f"env_id 不能以下划线开头（保留名空间）：{record.env_id!r}")
    if not record.name.strip():
        reasons.append("name 缺非空名称")
    parts = urlsplit(record.base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        reasons.append(f"base_url 必须是完整 http(s) URL：{record.base_url!r}")
    if record.auth.type not in AUTH_TYPES:
        reasons.append(f"auth.type 必须是 {'/'.join(AUTH_TYPES)}：{record.auth.type!r}")
    if record.auth.type != "none" and not record.auth.value.strip():
        reasons.append(f"auth.type={record.auth.type} 需要非空 value")
    if record.auth.type == "none" and record.auth.value:
        reasons.append("auth.type=none 时 value 必须为空")
    for key, value in record.headers.items():
        if not isinstance(key, str) or not isinstance(value, str):
            reasons.append("headers 必须是字符串键值对")
            break
    if record.status not in (_STATUS_ACTIVE, _STATUS_DELETED):
        reasons.append(f"status 只允许 active/deleted：{record.status!r}")
    if record.schema_version != ENVIRONMENTS_SCHEMA_VERSION:
        reasons.append(f"schema_version 只允许 {ENVIRONMENTS_SCHEMA_VERSION}：{record.schema_version!r}")
    return reasons


# --------------------------------------------------------------------------- #
# 存储与扫描
# --------------------------------------------------------------------------- #


def save_environment(root: str | Path, record: EnvRecord) -> None:
    """保存（upsert）一份环境档案；非法即拒，磁盘不留半份文件。"""
    reasons = _validate(record)
    if reasons:
        raise EnvironmentError(f"环境档案不合法：{'；'.join(reasons)}")
    directory = Path(root) / "environments"
    directory.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record.to_json(), ensure_ascii=False, indent=2) + "\n"
    (directory / f"{record.env_id}.json").write_text(text, encoding="utf-8")


def load_environments(root: str | Path) -> EnvironmentsScan:
    """扫描环境根：total 解析，坏档案进 invalid 明细不抛穿；缺目录 = 合法零态。"""
    directory = Path(root) / "environments"
    if not directory.is_dir():
        return EnvironmentsScan((), ())
    valid: list[EnvRecord] = []
    invalid: list[InvalidEnvironment] = []
    for entry in sorted(directory.iterdir(), key=lambda item: item.name):
        if not entry.is_file() or entry.name.startswith("_"):
            continue
        env_id = entry.stem
        raw = _read_json(entry)
        if raw is None:
            invalid.append(InvalidEnvironment(env_id=env_id, reason="文件不是可读的 JSON 对象"))
            continue
        record, reason = _env_from_json(raw, env_id)
        if record is None or reason is not None:
            invalid.append(InvalidEnvironment(env_id=env_id, reason=reason or "档案校验未通过"))
            continue
        valid.append(record)
    return EnvironmentsScan(tuple(valid), tuple(invalid))


def delete_environment(root: str | Path, env_id: str) -> None:
    """软删：status=deleted，档案保留（历史可查）；不存在的 id 报错。"""
    record = _must_load(root, env_id)
    save_environment(root, replace(record, status=_STATUS_DELETED))


# --------------------------------------------------------------------------- #
# 激活绑定（"当前被测目标"唯一真源）
# --------------------------------------------------------------------------- #


def set_active(root: str | Path, env_id: str | None) -> None:
    """设置/清除当前被测目标；绑定的环境必须存在且 active（invalid 不可绑定）。"""
    directory = Path(root) / "environments"
    if env_id is None:
        (directory / _ACTIVE_FILE).unlink(missing_ok=True)
        return
    resolve(root, env_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / _ACTIVE_FILE).write_text(json.dumps({"env_id": env_id}, ensure_ascii=False), encoding="utf-8")


def active_env_id(root: str | Path) -> str | None:
    """当前激活的环境 id；没绑定/绑定文件损坏按无绑定处理（total，不抛穿）。"""
    path = Path(root) / "environments" / _ACTIVE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    env_id = data.get("env_id") if isinstance(data, dict) else None
    return env_id if isinstance(env_id, str) and env_id else None


# --------------------------------------------------------------------------- #
# 解析（凭据唯一出口）
# --------------------------------------------------------------------------- #


def resolve(root: str | Path, env_id: str) -> ResolvedEnvironment:
    """解析一份**可绑定**的环境：不存在/已删/invalid 都拒绝并说明原因。"""
    scan = load_environments(root)
    record = next((item for item in scan.valid if item.env_id == env_id), None)
    if record is None:
        detail = next((item.reason for item in scan.invalid if item.env_id == env_id), None)
        suffix = f"：{detail}" if detail else "（不存在）"
        raise EnvironmentError(f"环境 {env_id!r} 不可绑定{suffix}")
    if record.status != _STATUS_ACTIVE:
        raise EnvironmentError(f"环境 {env_id!r} 已删除（status={record.status}），不可绑定")
    return _resolve_record(record)


def resolve_active(root: str | Path) -> ResolvedEnvironment | None:
    """当前绑定环境的解析结果；未绑定 → None，绑定存在但不可解析 → 告警 + None。

    None 不是静默降级：工具调用时如实报 ``env_not_bound``（人话指引）；
    告警保证"用户以为已绑定"不会无声成立。装配期消费（M2 工具注入）。
    """
    env_id = active_env_id(root)
    if env_id is None:
        return None
    try:
        return resolve(root, env_id)
    except EnvironmentError as exc:
        logsupport.warn("environment binding unresolvable", env=env_id, detail=str(exc))
        return None


def _resolve_record(record: EnvRecord) -> ResolvedEnvironment:
    """auth 类型 → 注入头；注入头**强制覆盖**模板同名头（凭据只由档案提供）。"""
    injection: dict[str, str] = {}
    if record.auth.type == "bearer":
        injection = {"Authorization": f"Bearer {record.auth.value}"}
    elif record.auth.type == "basic":
        injection = {"Authorization": f"Basic {record.auth.value}"}
    elif record.auth.type == "cookie":
        injection = {"Cookie": record.auth.value}
    headers = {**{str(key): str(value) for key, value in record.headers.items()}, **injection}
    return ResolvedEnvironment(
        env_id=record.env_id,
        base_url=record.base_url,
        headers=headers,
        tls_allow_self_signed=record.tls_allow_self_signed,
    )


def masked_view(record: EnvRecord) -> dict[str, Any]:
    """API/前端视图：auth 值恒为 ``***``（管理面永不回显凭据原文）。"""
    return {
        "env_id": record.env_id,
        "name": record.name,
        "base_url": record.base_url,
        "auth": {"type": record.auth.type, "value": "***" if record.auth.value else ""},
        "headers": dict(record.headers),
        "tls_allow_self_signed": record.tls_allow_self_signed,
        "note": record.note,
        "status": record.status,
    }


# --------------------------------------------------------------------------- #
# 内部：total 读取
# --------------------------------------------------------------------------- #


def _must_load(root: str | Path, env_id: str) -> EnvRecord:
    scan = load_environments(root)
    record = next((item for item in scan.valid if item.env_id == env_id), None)
    if record is None:
        raise EnvironmentError(f"没有找到环境 {env_id!r}。")
    return record


def _read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _env_from_json(data: Any, env_id: str) -> tuple[EnvRecord | None, str | None]:
    """JSON → 档案；任何结构问题返回 (None, 原因)，不抛穿。"""
    if not isinstance(data, dict):
        return None, "档案必须是 JSON 对象"
    unknown = sorted(set(data) - _EXPECTED_KEYS)
    if unknown:
        return None, f"未知字段：{unknown}"
    if data.get("schema_version") != ENVIRONMENTS_SCHEMA_VERSION:
        return None, f"schema_version 非法：{data.get('schema_version')!r}"
    if data.get("env_id") != env_id:
        return None, "档案名与 env_id 不一致（文件名是唯一权威）"
    for key in ("name", "base_url", "note", "status"):
        if not isinstance(data.get(key), str):
            return None, f"{key} 必须是字符串"
    auth = data.get("auth")
    if not isinstance(auth, dict) or not isinstance(auth.get("type"), str) or not isinstance(auth.get("value"), str):
        return None, "auth 必须是 {type, value} 表"
    headers = data.get("headers")
    if not isinstance(headers, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
    ):
        return None, "headers 必须是字符串键值对"
    record = EnvRecord(
        env_id=env_id,
        name=data["name"],
        base_url=data["base_url"],
        auth=AuthSpec(type=auth["type"], value=auth["value"]),
        headers=dict(headers),
        tls_allow_self_signed=bool(data.get("tls_allow_self_signed")),
        note=data["note"],
        status=data["status"],
    )
    reasons = _validate(record)
    if reasons:
        return None, "；".join(reasons)
    return record, None
