"""V8 测试平台 · TestPlan 校验与存储。

TestPlan 是产品资产：JSON 文件、版本化、可 review、可编译成 V8 Plan。
这里不执行 HTTP，也不调用模型。
"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .specs import SpecError, get_operations, get_spec

PLAN_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
STEP_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_HTTP_METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}
_STATUS_OPS = {"eq", "ne", "in", "lt", "lte", "gt", "gte"}
_JSON_OPS = {"eq", "ne", "exists", "contains", "type", "lt", "lte", "gt", "gte", "not_empty", "not_null"}
#: 模板草案只选公开只读接口；认证/私有资源交给 AI 设计或人工补充。
_PRIVATE_PATH_HINTS = ("/auth/", "/users/", "/cart", "/addresses", "/orders", "/admin")
_HEADER_OPS = {"eq", "ne", "exists", "contains"}
MAX_STEPS = 50
_VAR_RE = re.compile(r"\$\{([^}]+)\}")
_BUILTIN_VARS = frozenset({"run_id", "timestamp", "unique_email", "env_id"})


def _iter_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [item for child in value.values() for item in _iter_strings(child)]
    if isinstance(value, list):
        return [item for child in value for item in _iter_strings(child)]
    return []


def _validate_variables(steps: list[dict[str, Any]]) -> None:
    available = set(_BUILTIN_VARS)
    for step in steps:
        for text in _iter_strings(step.get("request")):
            for reference in _VAR_RE.findall(text):
                if reference not in available:
                    raise PlanError(
                        f"step {step['id']} 引用了未定义的变量 ${{{reference}}}；必须由前一步 extract 或内置变量提供"
                    )
        extract_raw = step.get("extract")
        extract: dict[str, Any] = extract_raw if isinstance(extract_raw, dict) else {}
        for key in extract:
            available.add(f"steps.{step['id']}.{key}")
        for text in _iter_strings(step.get("assertions")):
            for reference in _VAR_RE.findall(text):
                if reference not in available:
                    raise PlanError(
                        f"step {step['id']} 引用了未定义的变量 ${{{reference}}}；必须由前一步 extract 或内置变量提供"
                    )


class PlanError(ValueError):
    """TestPlan 不合法。"""


def _root(root: str | Path) -> Path:
    return Path(root) / "testplatform" / "plans"


def _plan_dir(root: str | Path, plan_id: str) -> Path:
    if not PLAN_ID_RE.match(plan_id):
        raise PlanError("plan_id 不合法（小写字母/数字/下划线/连字符，且以字母开头）。")
    return _root(root) / plan_id


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _path_matches(template: str, actual: str) -> bool:
    if template == actual:
        return True
    if "{" not in template:
        return False
    parts = re.split(r"\{[^/{}]+\}", template)
    pattern = r"[^/]+".join(re.escape(part) for part in parts)
    return re.fullmatch(pattern, actual) is not None


def _normalize_request(raw: Any, operation: dict[str, Any]) -> dict[str, Any]:
    request = _as_dict(raw)
    method = str(request.get("method") or operation.get("method") or "").upper()
    if method not in _HTTP_METHODS:
        raise PlanError(f"不支持的 HTTP method：{method!r}")
    expected_method = str(operation.get("method") or "").upper()
    if expected_method and method != expected_method:
        raise PlanError(f"method {method} 与 operation {operation.get('operation_id')} 的 {expected_method} 不一致")
    path = str(request.get("path") or operation.get("path") or "")
    if not path.startswith("/"):
        raise PlanError(f"path 必须以 / 开头：{path!r}")
    expected_path = str(operation.get("path") or "")
    if expected_path and not _path_matches(expected_path, path):
        raise PlanError(f"path {path} 与 operation {operation.get('operation_id')} 的 {expected_path} 不一致")
    query_raw = request.get("query")
    query: dict[str, Any] = query_raw if isinstance(query_raw, dict) else {}
    headers_raw = request.get("headers")
    headers: dict[str, Any] = headers_raw if isinstance(headers_raw, dict) else {}
    body = request.get("body")
    return {
        "method": method,
        "path": path,
        "query": {str(key): value for key, value in query.items()},
        "headers": {str(key): str(value) for key, value in headers.items()},
        "body": body,
    }


def _normalize_assertion(raw: Any) -> dict[str, Any]:  # noqa: C901
    if not isinstance(raw, dict):
        raise PlanError("assertion 必须是对象。")
    target = str(raw.get("target") or "").strip()
    op = str(raw.get("op") or "eq").strip()
    if not target:
        raise PlanError("assertion.target 必填。")
    if target == "status":
        if op not in _STATUS_OPS:
            raise PlanError(f"status 不支持 op={op!r}")
    elif target == "body" and op == "schema":
        pass
    elif target == "time_ms":
        if op not in {"lt", "lte", "gt", "gte"}:
            raise PlanError(f"time_ms 不支持 op={op!r}")
    elif target.startswith("header."):
        if op not in _HEADER_OPS:
            raise PlanError(f"header 不支持 op={op!r}")
    elif target.startswith("json."):
        if op not in _JSON_OPS:
            raise PlanError(f"json 不支持 op={op!r}")
    else:
        raise PlanError(f"不支持的 assertion.target：{target!r}")
    if "expected" not in raw and op != "exists":
        raise PlanError(f"assertion {target} op={op} 需要 expected")
    return {"target": target, "op": op, "expected": raw.get("expected")}


def _normalize_extract_path(raw: Any) -> str:
    text = str(raw).strip()
    for prefix in ("$.", "json.", "body_json.", "body."):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    # JSONPath 的 results[0].id / results['id'] 统一成点路径，交给运行时 _lookup。
    text = re.sub(r"\[(\d+)\]", r".\1", text)
    text = re.sub(r"\[['\"]([^'\"]+)['\"]\]", r".\1", text)
    return text.strip(".")


def _normalize_step(raw: Any, operations: dict[str, dict[str, Any]], used: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PlanError("step 必须是对象。")
    step_id = str(raw.get("id") or "").strip()
    if not STEP_ID_RE.match(step_id):
        raise PlanError(f"step.id 不合法：{step_id!r}")
    if step_id in used:
        raise PlanError(f"step.id 重复：{step_id}")
    used.add(step_id)
    operation_id = str(raw.get("operation_id") or "").strip()
    operation = operations.get(operation_id)
    if operation is None:
        raise PlanError(f"未知 operation_id：{operation_id!r}")
    request = _normalize_request(raw.get("request"), operation)
    assertions_raw = raw.get("assertions")
    if not isinstance(assertions_raw, list) or not assertions_raw:
        raise PlanError(f"step {step_id} 至少需要一个 assertion。")
    assertions = [_normalize_assertion(item) for item in assertions_raw]
    extract_raw = raw.get("extract")
    extract_map: dict[str, Any] = extract_raw if isinstance(extract_raw, dict) else {}
    extract = {str(key): _normalize_extract_path(value) for key, value in extract_map.items() if str(value).strip()}
    depends_raw = raw.get("depends_on")
    depends_on: list[Any] = depends_raw if isinstance(depends_raw, list) else []
    return {
        "id": step_id,
        "operation_id": operation_id,
        "request": request,
        "assertions": assertions,
        "extract": extract,
        "depends_on": [str(item) for item in depends_on],
        "gated": request["method"] in _WRITE_METHODS,
    }


def normalize_plan(root: str | Path, raw: dict[str, Any], *, spec_id: str) -> dict[str, Any]:
    spec = get_spec(root, spec_id)
    operations = {str(op.get("operation_id")): op for op in get_operations(root, spec_id)}
    plan = copy.deepcopy(raw)
    plan_id = str(plan.get("plan_id") or "").strip()
    if not PLAN_ID_RE.match(plan_id):
        plan_id = f"plan_{uuid.uuid4().hex[:8]}"
    steps_raw = plan.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise PlanError("TestPlan 至少需要一个 step。")
    if len(steps_raw) > MAX_STEPS:
        raise PlanError(f"TestPlan 超过 {MAX_STEPS} 步上限。")
    used: set[str] = set()
    steps = [_normalize_step(item, operations, used) for item in steps_raw]
    for step in steps:
        unknown = [dep for dep in step["depends_on"] if dep not in used]
        if unknown:
            raise PlanError(f"step {step['id']} 依赖未知步骤：{unknown}")
    _validate_variables(steps)
    provenance_raw = plan.get("provenance")
    provenance: dict[str, Any] = provenance_raw if isinstance(provenance_raw, dict) else {}
    tags_raw = plan.get("tags")
    tags: list[Any] = tags_raw if isinstance(tags_raw, list) else []
    return {
        "plan_id": plan_id,
        "name": str(plan.get("name") or spec.get("name") or "未命名测试计划").strip(),
        "env_id": str(plan.get("env_id") or spec.get("env_id") or "").strip(),
        "spec_id": spec_id,
        "spec_sha256": spec.get("sha256", ""),
        "status": "draft",
        "version": 1,
        "steps": steps,
        "tags": [str(item) for item in tags],
        "provenance": {
            "origin": str(provenance.get("origin") or "human"),
            "model": str(provenance.get("model") or ""),
            "prompt_hash": str(provenance.get("prompt_hash") or ""),
            "source_run_id": provenance.get("source_run_id"),
        },
        "created_at": _now(),
        "updated_at": _now(),
    }


def save_plan(root: str | Path, plan: dict[str, Any]) -> dict[str, Any]:
    plan_id = str(plan.get("plan_id") or "")
    directory = _plan_dir(root, plan_id)
    _atomic_write(directory / "plan.json", json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    meta = {
        "plan_id": plan_id,
        "name": plan.get("name", ""),
        "env_id": plan.get("env_id", ""),
        "spec_id": plan.get("spec_id", ""),
        "status": plan.get("status", "draft"),
        "version": plan.get("version", 1),
        "updated_at": plan.get("updated_at", _now()),
    }
    _atomic_write(directory / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return plan


def list_plans(root: str | Path) -> list[dict[str, Any]]:
    base = _root(root)
    if not base.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        try:
            meta = json.loads((entry / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            rows.append(meta)
    return rows


def get_plan(root: str | Path, plan_id: str) -> dict[str, Any]:
    directory = _plan_dir(root, plan_id)
    try:
        data = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanError(f"没有找到 TestPlan {plan_id}。") from exc
    if not isinstance(data, dict):
        raise PlanError(f"TestPlan {plan_id} 不合法。")
    return data


def update_plan(root: str | Path, plan_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    plan = get_plan(root, plan_id)
    if plan.get("status") == "approved":
        raise PlanError("已批准的 TestPlan 不能直接修改；请复制新版本。")
    normalized = normalize_plan(root, {**plan, **patch, "plan_id": plan_id}, spec_id=str(plan.get("spec_id") or ""))
    normalized["created_at"] = plan.get("created_at", normalized["created_at"])
    normalized["version"] = int(plan.get("version", 1)) + 1
    normalized["status"] = "draft"
    return save_plan(root, normalized)


def approve_plan(root: str | Path, plan_id: str) -> dict[str, Any]:
    plan = get_plan(root, plan_id)
    plan["status"] = "approved"
    plan["updated_at"] = _now()
    return save_plan(root, plan)


def delete_plan(root: str | Path, plan_id: str) -> None:
    directory = _plan_dir(root, plan_id)
    if not directory.is_dir():
        raise PlanError(f"没有找到 TestPlan {plan_id}。")
    for child in directory.iterdir():
        child.unlink()
    directory.rmdir()


def has_write_steps(plan: dict[str, Any]) -> bool:
    steps = plan.get("steps")
    if not isinstance(steps, list):
        return False
    return any(
        isinstance(step, dict)
        and isinstance(step.get("request"), dict)
        and str(step["request"].get("method") or "").upper() in _WRITE_METHODS
        for step in steps
    )


def fallback_design(
    root: str | Path,
    *,
    spec_id: str,
    intent: str,
    business_rules: str = "",
) -> dict[str, Any]:
    """无模型/模型失败时的确定性草案：只选可读 operation + 状态断言。"""
    operations = get_operations(root, spec_id)
    steps: list[dict[str, Any]] = []
    for operation in operations:
        method = str(operation.get("method") or "").upper()
        if method not in {"GET", "HEAD", "OPTIONS"}:
            continue
        path = str(operation.get("path") or "")
        if "{" in path or operation.get("security") or any(hint in path for hint in _PRIVATE_PATH_HINTS):
            # 模板草案不猜路径参数、不假装已认证；交给 AI 设计或人工补。
            continue
        operation_id = str(operation.get("operation_id") or "")
        if not operation_id or not STEP_ID_RE.match(operation_id):
            continue
        responses_raw = operation.get("responses")
        responses: dict[str, Any] = responses_raw if isinstance(responses_raw, dict) else {}
        expected = None
        for code in ("200", "201", "204", "2xx"):
            if code in responses:
                expected = 200 if code == "2xx" else int(code)
                break
        if expected is None:
            expected = 200
        steps.append(
            {
                "id": operation_id,
                "operation_id": operation_id,
                "request": {
                    "method": method,
                    "path": str(operation.get("path") or ""),
                    "query": {},
                    "headers": {},
                    "body": None,
                },
                "assertions": [{"target": "status", "op": "eq", "expected": expected}],
                "extract": {},
                "depends_on": [],
            }
        )
        if len(steps) >= 20:
            break
    if not steps:
        raise PlanError("Spec 中没有可用于模板草案的只读 operation。")
    plan_id = f"plan_{uuid.uuid4().hex[:8]}"
    return {
        "plan_id": plan_id,
        "name": f"{intent or '接口冒烟'}（模板草案）",
        "env_id": get_spec(root, spec_id).get("env_id", ""),
        "spec_id": spec_id,
        "status": "draft",
        "version": 1,
        "steps": steps,
        "tags": ["template", "readonly"],
        "provenance": {"origin": "template", "model": "", "prompt_hash": "", "source_run_id": None},
        "created_at": _now(),
        "updated_at": _now(),
    }


__all__ = [
    "PlanError",
    "SpecError",
    "approve_plan",
    "delete_plan",
    "fallback_design",
    "get_plan",
    "has_write_steps",
    "list_plans",
    "normalize_plan",
    "save_plan",
    "update_plan",
]
