"""V8 测试平台 · 确定性 TestPlan 执行器。

只执行 HTTP + 断言，不调用任何模型。测试结论与 V8 ``run.completed`` 分开：
``TestRun.status`` 才是测试 pass/fail。
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import jsonschema

from ..environments import EnvironmentError, resolve
from .plans import get_plan, has_write_steps

_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_MAX_BODY = 2_000_000


def _is_loopback(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


class TestPlatformError(ValueError):
    """测试平台可预期失败（写审批、环境缺失、计划非法）。"""

    __test__ = False

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _root(root: str | Path) -> Path:
    return Path(root) / "testplatform" / "test-runs"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _lookup(value: Any, path: str) -> Any:
    current = value
    for part in [item for item in path.split(".") if item]:
        if isinstance(current, dict):
            if part not in current:
                raise KeyError(path)
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError) as exc:
                raise KeyError(path) from exc
        else:
            raise KeyError(path)
    return current


def _substitute(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        for key, replacement in variables.items():
            value = value.replace("${" + key + "}", str(replacement))
        return value
    if isinstance(value, list):
        return [_substitute(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, variables) for key, item in value.items()}
    return value


def _safe_actual(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if len(text) > 80 and any(marker in text for marker in (".", "_", "-")):
            return "<redacted>"
        return text[:200]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return f"<{type(value).__name__}>"


def _assert_one(assertion: dict[str, Any], *, status: int, headers: Any, body: Any, elapsed_ms: int) -> dict[str, Any]:  # noqa: C901
    target = str(assertion.get("target") or "")
    op = str(assertion.get("op") or "eq")
    expected = assertion.get("expected")
    actual: Any
    passed = False
    reason = ""
    try:
        if target == "status":
            actual = status
            number = _as_number(expected)
            if op == "eq":
                passed = status == expected
            elif op == "ne":
                passed = status != expected
            elif op == "in":
                passed = isinstance(expected, list) and status in expected
            elif op == "lt":
                passed = number is not None and status < number
            elif op == "lte":
                passed = number is not None and status <= number
            elif op == "gt":
                passed = number is not None and status > number
            elif op == "gte":
                passed = number is not None and status >= number
        elif target == "time_ms":
            actual = elapsed_ms
            number = _as_number(expected)
            passed = number is not None and {
                "lt": elapsed_ms < number,
                "lte": elapsed_ms <= number,
                "gt": elapsed_ms > number,
                "gte": elapsed_ms >= number,
            }.get(op, False)
        elif target.startswith("header."):
            name = target.split(".", 1)[1].lower()
            header_map = {str(key).lower(): value for key, value in (headers or {}).items()}
            actual = header_map.get(name)
            if op == "exists":
                passed = actual is not None
            elif op == "eq":
                passed = actual == expected
            elif op == "ne":
                passed = actual != expected
            elif op == "contains":
                passed = actual is not None and str(expected) in str(actual)
        elif target.startswith("json."):
            path = target.split(".", 1)[1]
            try:
                actual = _lookup(body, path)
            except KeyError:
                actual = None
                if op == "exists":
                    passed = False
                else:
                    raise
            if op in {"exists", "not_null"}:
                passed = actual is not None
            elif op == "not_empty":
                passed = actual not in (None, "", [], {})
            elif op == "eq":
                passed = actual == expected
            elif op == "ne":
                passed = actual != expected
            elif op == "contains":
                passed = actual is not None and str(expected) in str(actual)
            elif op == "type":
                type_map = {"str": str, "dict": dict, "list": list, "int": int, "float": float, "bool": bool}
                wanted = type_map.get(str(expected))
                passed = wanted is not None and isinstance(actual, wanted)
            elif op in {"lt", "lte", "gt", "gte"}:
                number = _as_number(actual)
                target_number = _as_number(expected)
                passed = (
                    number is not None
                    and target_number is not None
                    and {
                        "lt": number < target_number,
                        "lte": number <= target_number,
                        "gt": number > target_number,
                        "gte": number >= target_number,
                    }[op]
                )
        elif target == "body" and op == "schema":
            actual = "<json>"
            jsonschema.validate(instance=body, schema=expected)
            passed = True
        else:
            reason = f"未知断言 {target}/{op}"
    except jsonschema.ValidationError as exc:
        reason = f"schema 不匹配：{exc.message}"
    except Exception as exc:  # noqa: BLE001 - 断言异常按失败记录，不中断 run
        reason = f"{type(exc).__name__}: {exc}"
    return {
        "target": target,
        "op": op,
        "expected": _safe_actual(expected),
        "actual": _safe_actual(actual),
        "status": "passed" if passed else "failed",
        "reason": reason,
    }


def _request_body(value: Any) -> tuple[Any, dict[str, str]]:
    if value is None:
        return None, {}
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False), {"Content-Type": "application/json"}
    return str(value), {}


def _run_id() -> str:
    return "tr_" + uuid.uuid4().hex[:12]


def run_plan(  # noqa: C901
    root: str | Path,
    plan_id: str,
    *,
    approve_writes: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    plan = get_plan(root, plan_id)
    if plan.get("status") != "approved":
        raise TestPlatformError("plan_not_approved", "TestPlan 需要先 review 并批准后才能运行。")
    if has_write_steps(plan) and not approve_writes:
        raise TestPlatformError("write_approval_required", "TestPlan 包含写请求；请明确批准写操作后再运行。")
    env_id = str(plan.get("env_id") or "")
    try:
        env = resolve(root, env_id)
    except EnvironmentError as exc:
        raise TestPlatformError("env_unavailable", str(exc)) from exc
    timeout = 30.0
    started = time.time()
    test_run_id = _run_id()
    results: list[dict[str, Any]] = []
    variables: dict[str, Any] = {
        "run_id": test_run_id,
        "env_id": env_id,
        "timestamp": str(int(started)),
        "unique_email": f"qa_{test_run_id}@example.com",
    }
    client = httpx.Client(
        follow_redirects=False,
        verify=not env.tls_allow_self_signed,
        timeout=timeout,
        transport=transport,
        trust_env=not _is_loopback(env.base_url),
    )
    try:
        steps_raw = plan.get("steps")
        steps = steps_raw if isinstance(steps_raw, list) else []
        for raw_step in steps:
            step = _as_dict(raw_step)
            step_id = str(step.get("id") or "")
            request = _as_dict(step.get("request"))
            method = str(request.get("method") or "GET").upper()
            request_path = str(_substitute(request.get("path") or "/", variables))
            query = _as_dict(_substitute(request.get("query") or {}, variables))
            headers = {
                **{str(key): str(value) for key, value in env.headers.items()},
                **{
                    str(key): str(value)
                    for key, value in _as_dict(_substitute(request.get("headers") or {}, variables)).items()
                },
            }
            body_text, content_headers = _request_body(_substitute(request.get("body"), variables))
            headers = {**content_headers, **headers}
            url = env.base_url.rstrip("/") + request_path
            began = time.perf_counter()
            status = 0
            response_headers: dict[str, str] = {}
            response_body: Any = None
            error = ""
            try:
                response = client.request(method, url, params=query, headers=headers, content=body_text)
                status = response.status_code
                response_headers = {str(key): value for key, value in response.headers.items()}
                raw = response.text[:_MAX_BODY]
                try:
                    response_body = json.loads(raw)
                except ValueError:
                    response_body = raw
            except httpx.TimeoutException:
                error = "timeout"
            except httpx.TransportError as exc:
                error = f"connection_reset: {exc}"
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"
            elapsed_ms = int((time.perf_counter() - began) * 1000)
            if not error:
                for key, extract_path in _as_dict(step.get("extract")).items():
                    try:
                        target = str(extract_path)
                        value = _lookup(response_body, target)
                        variables[f"steps.{step_id}.{key}"] = value
                    except KeyError:
                        variables[f"steps.{step_id}.{key}"] = None
            assertions = [
                _assert_one(
                    {
                        **item,
                        "expected": _substitute(item.get("expected"), variables),
                    },
                    status=status,
                    headers=response_headers,
                    body=response_body,
                    elapsed_ms=elapsed_ms,
                )
                for item in (step.get("assertions") or [])
                if isinstance(item, dict)
            ]
            step_passed = not error and bool(assertions) and all(item["status"] == "passed" for item in assertions)
            results.append(
                {
                    "step_id": step_id,
                    "method": method,
                    "path": request_path,
                    "status": status,
                    "elapsed_ms": elapsed_ms,
                    "error": error,
                    "assertions": assertions,
                    "status_verdict": "passed" if step_passed else "failed",
                }
            )
            if error:
                continue
    finally:
        client.close()
    verdict = "passed" if results and all(item["status_verdict"] == "passed" for item in results) else "failed"
    test_run = {
        "test_run_id": test_run_id,
        "plan_id": plan_id,
        "plan_version": plan.get("version", 1),
        "env_id": env_id,
        "status": verdict,
        "started_at": _now(),
        "finished_at": _now(),
        "duration_ms": int((time.time() - started) * 1000),
        "results": results,
    }
    run_path = _root(root) / f"{test_run['test_run_id']}.json"
    _atomic_write(run_path, json.dumps(test_run, ensure_ascii=False, indent=2) + "\n")
    return test_run


def list_test_runs(root: str | Path, limit: int = 50) -> list[dict[str, Any]]:
    base = _root(root)
    if not base.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for entry in sorted(base.glob("tr_*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:limit]:
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            rows.append(data)
    return rows


def get_test_run(root: str | Path, test_run_id: str) -> dict[str, Any]:
    if not test_run_id.startswith("tr_") or not test_run_id.replace("tr_", "").isalnum():
        raise TestPlatformError("bad_test_run_id", "test_run_id 不合法。")
    path = _root(root) / f"{test_run_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TestPlatformError("not_found", "没有找到测试运行。") from exc
    if not isinstance(data, dict):
        raise TestPlatformError("not_found", "没有找到测试运行。")
    return data


__all__ = [
    "TestPlatformError",
    "get_test_run",
    "list_test_runs",
    "run_plan",
]
