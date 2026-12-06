"""从接口文档生成「候选判定标准」：用户只确认，不写断言。

产品前提（用户访谈）：用户手里通常只有一份 API 文档，他不知道"判定标准"该写什么。
所以标准的第一版不能让他填谓词/字段/期望，而应由文档推导出**人话候选**：

* 每个接口一条「返回 <成功码>」；
* 成功响应 schema 里 required 的字段，每个一条「返回体包含 <字段>」；
* 写操作（POST/PUT/PATCH/DELETE）显式标注：它会真实改变环境。

候选只是**草稿**：必须由用户在界面上勾选确认后才落库（`status=active`）。
这里不写文件、不调模型；纯读取 operation index。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .specs import get_operations, get_spec

MAX_CANDIDATES = 60
_MAX_FIELDS_PER_OPERATION = 3
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_SUCCESS_CODES = ("200", "201", "202", "204")


def _success_code(responses: Any) -> int:
    """文档里声明的成功码；没写就按 GET=200、写=201 的保守默认。"""
    table = responses if isinstance(responses, dict) else {}
    for code in _SUCCESS_CODES:
        if code in table:
            return int(code)
    if "2xx" in table:
        return 200
    return 200


def _required_fields(operation: dict[str, Any]) -> list[str]:
    """成功响应 schema 的 required 字段（最多 3 个，且只认字符串）。"""
    responses = operation.get("responses")
    table = responses if isinstance(responses, dict) else {}
    for code in _SUCCESS_CODES:
        entry = table.get(code)
        if not isinstance(entry, dict):
            continue
        schema = entry.get("schema")
        if not isinstance(schema, dict):
            continue
        required = schema.get("required")
        if isinstance(required, list):
            return [str(item) for item in required if isinstance(item, str)][:_MAX_FIELDS_PER_OPERATION]
    return []


def _standard_id(operation_id: str, suffix: str) -> str:
    """候选 id：小写字母开头、只含 [a-z0-9_-]、长度 <= 64。"""
    base = re.sub(r"[^a-z0-9_-]+", "_", operation_id.lower()).strip("_")[:40] or "rule"
    if not base[0].isalpha():
        base = f"s_{base}"
    text = f"{base}_{suffix}".lower()
    return text[:64]


def _row(
    standard_id: str,
    *,
    scene: str,
    business: str,
    operation: str,
    predicate: str,
    field: str,
    expected: Any,
    kind: str,
    write: bool,
) -> dict[str, Any]:
    return {
        "standard_id": standard_id,
        "scene": scene,
        "business": business,
        "operation": operation,
        "kind": kind,
        "write": write,
        "assertion": {
            "predicate": predicate,
            "operation": operation,
            "field": field,
            "expected": expected,
        },
    }


def candidates(root: str | Path, spec_id: str) -> list[dict[str, Any]]:
    """从 Spec 的 operation index 推导候选标准（按接口顺序，去重）。"""
    get_spec(root, spec_id)  # 存在性校验：spec 不存在时抛 SpecError
    rows: list[dict[str, Any]] = []
    used: set[str] = set()
    for operation in get_operations(root, spec_id):
        if not isinstance(operation, dict):
            continue
        method = str(operation.get("method") or "").upper()
        path = str(operation.get("path") or "")
        operation_id = str(operation.get("operation_id") or "")
        if not method or not path.startswith("/") or not operation_id:
            continue
        write = method in _WRITE_METHODS
        binding = f"{method} {path}"
        scene = str(operation.get("summary") or binding)[:80]
        code = _success_code(operation.get("responses"))
        rows.append(
            _row(
                _unique(_standard_id(operation_id, "status"), used),
                scene=scene,
                business=f"{binding} 返回 {code}",
                operation=binding,
                predicate="status_eq",
                field="",
                expected=code,
                kind="status",
                write=write,
            )
        )
        for field in _required_fields(operation):
            rows.append(
                _row(
                    _unique(_standard_id(operation_id, f"has_{field}"), used),
                    scene=scene,
                    business=f"{binding} 的返回体包含 {field}",
                    operation=binding,
                    predicate="field_present",
                    field=f"body_json.{field}",
                    expected=None,
                    kind="field",
                    write=write,
                )
            )
        if len(rows) >= MAX_CANDIDATES:
            break
    return rows[:MAX_CANDIDATES]


def _unique(standard_id: str, used: set[str]) -> str:
    candidate = standard_id
    index = 2
    while candidate in used:
        suffix = f"_{index}"
        candidate = standard_id[: 64 - len(suffix)] + suffix
        index += 1
    used.add(candidate)
    return candidate


__all__ = ["MAX_CANDIDATES", "candidates"]
