"""API Studio 核心：OpenAPI 契约解析、文档合规审计与 4 维 AI 测试用例工坊。"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from .context.assembler import ContextAssembler, resolve_model_prompt
from .ports import ModelPort, ModelUnavailable

_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_VALID_CATEGORIES = ("positive", "negative", "boundary", "security")
MAX_SPEC_BYTES = 2 * 1024 * 1024


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def fetch_spec_from_url(url: str, *, timeout_s: float = 15.0) -> str:
    """拉取本地或远程 OpenAPI/Swagger Schema 文本（支持 JSON/YAML）。"""
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("OpenAPI URL 必须以 http:// 或 https:// 开头")
    req = urllib.request.Request(cleaned, headers={"User-Agent": "JAgent-ApiStudio/1.0"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
        data = bytes(resp.read(MAX_SPEC_BYTES + 1))
    if len(data) > MAX_SPEC_BYTES:
        raise ValueError(f"OpenAPI 文档超过 {MAX_SPEC_BYTES} 字节上限")
    return data.decode("utf-8", errors="replace")


def _resolve_ref(doc: Mapping[str, Any], schema: Any, depth: int = 0) -> dict[str, Any]:
    if not isinstance(schema, Mapping):
        return {}
    if depth > 6:
        return dict(schema)
    ref = str(schema.get("$ref") or "")
    if ref.startswith("#/"):
        cur: Any = doc
        for part in ref[2:].split("/"):
            if isinstance(cur, Mapping) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if isinstance(cur, Mapping):
            return _resolve_ref(doc, cur, depth + 1)
    out = dict(schema)
    if isinstance(out.get("properties"), Mapping):
        out["properties"] = {str(k): _resolve_ref(doc, v, depth + 1) for k, v in out["properties"].items()}
    if isinstance(out.get("items"), Mapping):
        out["items"] = _resolve_ref(doc, out["items"], depth + 1)
    return out


def _extract_body_schema(doc: Mapping[str, Any], op: Mapping[str, Any]) -> dict[str, Any]:
    rb = op.get("requestBody")
    if isinstance(rb, Mapping):
        content = rb.get("content")
        if isinstance(content, Mapping):
            for mime in ("application/json", "multipart/form-data", "application/x-www-form-urlencoded"):
                media = content.get(mime)
                if isinstance(media, Mapping) and isinstance(media.get("schema"), Mapping):
                    return _resolve_ref(doc, media["schema"])
            for media in content.values():
                if isinstance(media, Mapping) and isinstance(media.get("schema"), Mapping):
                    return _resolve_ref(doc, media["schema"])
    for param in op.get("parameters") or ():
        if isinstance(param, Mapping) and param.get("in") == "body" and isinstance(param.get("schema"), Mapping):
            return _resolve_ref(doc, param["schema"])
    return {}


def _extract_operation(
    doc: Mapping[str, Any],
    *,
    path: str,
    method: str,
    op: Mapping[str, Any],
    global_security: Any,
) -> dict[str, Any]:
    upper = method.upper()
    op_id = str(op.get("operationId") or f"{method.lower()}_{re.sub(r'[^a-zA-Z0-9]+', '_', path).strip('_')}")
    params = []
    for p in op.get("parameters") or ():
        if isinstance(p, Mapping) and p.get("in") != "body":
            params.append(
                {
                    "name": str(p.get("name") or ""),
                    "in": str(p.get("in") or "query"),
                    "required": bool(p.get("required", False)),
                    "schema": _resolve_ref(doc, p.get("schema") or {}),
                }
            )
    raw_resps = op.get("responses")
    responses = (
        {str(k): str(v.get("description") or "") for k, v in raw_resps.items() if isinstance(v, Mapping)}
        if isinstance(raw_resps, Mapping)
        else {}
    )
    sec = op.get("security") if "security" in op else global_security
    tags = [str(t) for t in (op.get("tags") or ()) if str(t).strip()]
    return {
        "operation_id": op_id,
        "method": upper,
        "path": path,
        "summary": str(op.get("summary") or "").strip(),
        "description": str(op.get("description") or "").strip(),
        "tags": tags or ["default"],
        "parameters": params,
        "request_body_schema": _extract_body_schema(doc, op),
        "responses": responses,
        "requires_auth": bool(sec),
        "is_write": upper in _WRITE_METHODS,
    }


def parse_openapi_spec(raw_text: str) -> dict[str, Any]:
    """解析 OpenAPI 3.0 / Swagger 2.0（JSON 或 YAML）并返回规范化项目结构。"""
    text = raw_text.strip()
    if not text:
        raise ValueError("OpenAPI 内容不能为空")
    try:
        doc = json.loads(text) if text.startswith("{") else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"无法解析 OpenAPI 文档：{exc}") from exc
    if not isinstance(doc, Mapping) or not isinstance(doc.get("paths"), Mapping):
        raise ValueError("无效的 OpenAPI/Swagger 文档：缺少 paths 字段")

    raw_info = doc.get("info")
    info: Mapping[str, Any] = raw_info if isinstance(raw_info, Mapping) else {}
    servers = [
        str(s.get("url") or "").strip()
        for s in (doc.get("servers") or ())
        if isinstance(s, Mapping) and str(s.get("url") or "").strip()
    ]
    global_sec = doc.get("security") or []
    operations: list[dict[str, Any]] = []
    for path, path_item in doc["paths"].items():
        if not isinstance(path_item, Mapping):
            continue
        for method, op in path_item.items():
            if str(method).lower() not in _HTTP_METHODS or not isinstance(op, Mapping):
                continue
            operations.append(
                _extract_operation(
                    doc,
                    path=str(path),
                    method=str(method),
                    op=op,
                    global_security=global_sec,
                )
            )
    if not operations:
        raise ValueError("OpenAPI 文档中未发现任何可用接口")
    return {
        "title": str(info.get("title") or "Untitled API").strip(),
        "version": str(info.get("version") or "1.0.0").strip(),
        "servers": servers,
        "operations": operations,
    }


def _audit_single_operation(op: Mapping[str, Any]) -> tuple[list[dict[str, str]], int]:
    issues: list[dict[str, str]] = []
    passed = 0
    oid = str(op.get("operation_id") or "")
    target = f"{op.get('method')} {op.get('path')}"
    if str(op.get("summary") or "").strip():
        passed += 1
    else:
        issues.append(
            {
                "severity": "warning",
                "operation_id": oid,
                "target": target,
                "rule": "missing_summary",
                "message": "缺少接口摘要 summary",
            }
        )

    raw_resps = op.get("responses")
    resps: Mapping[str, Any] = raw_resps if isinstance(raw_resps, Mapping) else {}
    if any(code.startswith("2") for code in resps):
        passed += 1
    else:
        issues.append(
            {
                "severity": "error",
                "operation_id": oid,
                "target": target,
                "rule": "missing_2xx",
                "message": "未定义 2xx 成功响应",
            }
        )

    if any(code.startswith("4") for code in resps):
        passed += 1
    else:
        issues.append(
            {
                "severity": "info",
                "operation_id": oid,
                "target": target,
                "rule": "missing_4xx",
                "message": "建议补充 400/401/404 等错误响应码定义",
            }
        )

    if op.get("is_write") and op.get("method") in ("POST", "PUT", "PATCH") and not op.get("request_body_schema"):
        issues.append(
            {
                "severity": "warning",
                "operation_id": oid,
                "target": target,
                "rule": "missing_request_schema",
                "message": "写操作缺少请求体 Schema 定义",
            }
        )
    else:
        passed += 1
    return issues, passed


def run_compliance_audit(
    project: Mapping[str, Any],
    model: ModelPort | None = None,
    *,
    assembler: ContextAssembler | None = None,
) -> dict[str, Any]:
    """执行确定性 OpenAPI 合规检查，并可选叠加 BYO-LLM 语义审查建议。"""
    ops = list(project.get("operations") or ())
    issues: list[dict[str, str]] = []
    passed = 0
    total_checks = max(1, len(ops) * 4)
    for op in ops:
        op_issues, op_passed = _audit_single_operation(op)
        issues.extend(op_issues)
        passed += op_passed

    score = round(min(100.0, (passed / total_checks) * 100.0), 1)
    llm_notes = ""
    if model is not None:
        brief = "\n".join(f"- {o['method']} {o['path']} ({o.get('summary') or 'no summary'})" for o in ops[:30])
        project_id = str(project.get("id") or project.get("project_id") or "default")
        system, prompt = resolve_model_prompt(
            assembler,
            session_id=f"api_studio:{project_id}",
            purpose="compliance_audit",
            role_text="你是资深 API 架构师。用不超过 3 条简明中文要点指出这组接口契约最关键的设计改进点。",
            prompt_text=f"接口列表：\n{brief}",
        )
        try:
            reply = model.complete(
                system=system,
                prompt=prompt,
                temperature=0.1,
                thinking="disabled",
            )
            llm_notes = (reply.text or "").strip()[:1200]
        except (ModelUnavailable, RuntimeError, ValueError):
            llm_notes = ""
    return {
        "score": score,
        "total_operations": len(ops),
        "passed_checks": passed,
        "total_checks": total_checks,
        "issues": issues,
        "llm_notes": llm_notes,
        "audited_at": _utc_now(),
    }


_STRING_SAMPLE_RULES: tuple[tuple[tuple[str, ...], Any], ...] = (
    (("email",), "demo@example.com"),
    (("password",), "Pass123456!"),
    (("phone", "mobile"), "13800138000"),
    (("name",), "Demo Item"),
)


def _sample_string_by_name(low: str, name: str) -> str:
    for keys, val in _STRING_SAMPLE_RULES:
        if any(k in low for k in keys):
            return str(val)
    return f"sample_{name or 'val'}"


def _semantic_sample_value(name: str, schema: Mapping[str, Any]) -> Any:
    for key in ("example", "default"):
        if key in schema:
            return schema[key]
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    low = name.lower()
    typ = str(schema.get("type") or "string").lower()
    if typ in ("integer", "number"):
        if any(k in low for k in ("price", "cents", "amount")):
            return 1990
        if any(k in low for k in ("qty", "quantity", "count")):
            return 1
        return 100 if typ == "integer" else 1.0
    if typ == "boolean":
        return True
    if typ == "array":
        raw_items = schema.get("items")
        items_schema: Mapping[str, Any] = raw_items if isinstance(raw_items, Mapping) else {}
        return [_semantic_sample_value(name, items_schema)]
    if typ == "object":
        return _sample_object_from_schema(schema)
    return _sample_string_by_name(low, name)


def _sample_object_from_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return {}
    return {str(k): _semantic_sample_value(str(k), v if isinstance(v, Mapping) else {}) for k, v in props.items()}


def _build_deterministic_cases(op: Mapping[str, Any], categories: Sequence[str]) -> list[dict[str, Any]]:
    method = str(op.get("method") or "GET")
    path = str(op.get("path") or "/")
    oid = str(op.get("operation_id") or "")
    body = _sample_object_from_schema(op.get("request_body_schema") or {})
    requires_auth = bool(op.get("requires_auth", False))
    is_write = bool(op.get("is_write", False))
    cases: list[dict[str, Any]] = []

    if "positive" in categories:
        cases.append(
            {
                "id": f"case_{uuid.uuid4().hex[:8]}",
                "operation_id": oid,
                "name": f"[正向] {method} {path}",
                "category": "positive",
                "method": method,
                "path": path,
                "headers": {},
                "query_params": {},
                "body": body or None,
                "requires_auth": requires_auth,
                "is_write": is_write,
                "depends_on": [],
                "extract": {},
                "assertions": [{"type": "status_in", "expected": [200, 201, 204]}],
                "enabled": True,
            }
        )
    if "negative" in categories:
        bad_body = {} if body else {"__invalid__": True}
        cases.append(
            {
                "id": f"case_{uuid.uuid4().hex[:8]}",
                "operation_id": oid,
                "name": f"[异常] {method} {path} 非法参数",
                "category": "negative",
                "method": method,
                "path": path,
                "headers": {},
                "query_params": {"page": -1} if method == "GET" else {},
                "body": bad_body if is_write else None,
                "requires_auth": requires_auth,
                "is_write": is_write,
                "depends_on": [],
                "extract": {},
                "assertions": [{"type": "status_in", "expected": [400, 404, 422]}],
                "enabled": True,
            }
        )
    if "boundary" in categories:
        b_body = {k: (0 if isinstance(v, (int, float)) else "") for k, v in body.items()} if body else None
        cases.append(
            {
                "id": f"case_{uuid.uuid4().hex[:8]}",
                "operation_id": oid,
                "name": f"[边界] {method} {path} 极值/空边界",
                "category": "boundary",
                "method": method,
                "path": path,
                "headers": {},
                "query_params": {"page_size": 1000} if method == "GET" else {},
                "body": b_body,
                "requires_auth": requires_auth,
                "is_write": is_write,
                "depends_on": [],
                "extract": {},
                "assertions": [{"type": "status_in", "expected": [200, 400, 422]}],
                "enabled": True,
            }
        )
    if "security" in categories and requires_auth:
        cases.append(
            {
                "id": f"case_{uuid.uuid4().hex[:8]}",
                "operation_id": oid,
                "name": f"[安全] {method} {path} 未鉴权拦截",
                "category": "security",
                "method": method,
                "path": path,
                "headers": {},
                "query_params": {},
                "body": body or None,
                "requires_auth": False,
                "is_write": False,
                "depends_on": [],
                "extract": {},
                "assertions": [{"type": "status_in", "expected": [401, 403]}],
                "enabled": True,
            }
        )
    return cases


def _try_llm_cases(
    ops: Sequence[Mapping[str, Any]],
    *,
    categories: Sequence[str],
    custom_instructions: str,
    model: ModelPort,
    assembler: ContextAssembler | None = None,
    session_id: str = "api_studio:default",
) -> list[dict[str, Any]] | None:
    compact_ops = [
        {
            "operation_id": o["operation_id"],
            "method": o["method"],
            "path": o["path"],
            "summary": o.get("summary", ""),
            "requires_auth": o.get("requires_auth", False),
            "request_body_schema": o.get("request_body_schema", {}),
        }
        for o in ops[:12]
    ]
    prompt = (
        f"请为以下 OpenAPI 接口生成测试用例 JSON 数组（只输出 JSON 数组，不要 Markdown 围栏）。\n"
        f"需要覆盖维度：{', '.join(categories)}。\n"
        f"额外业务约束：{custom_instructions or '无'}\n"
        f'每条结构：{{"operation_id","name","category","method","path","query_params","body","requires_auth","is_write","assertions":[{{"type":"status_in","expected":[200]}}]}}\n'
        f"接口定义：\n{json.dumps(compact_ops, ensure_ascii=False)}"
    )
    system, prompt = resolve_model_prompt(
        assembler,
        session_id=session_id,
        purpose="generate_cases",
        role_text="你是专业 API 测试工程师。严格输出合法 JSON 数组。",
        prompt_text=prompt,
    )
    try:
        reply = model.complete(
            system=system,
            prompt=prompt,
            temperature=0.1,
            thinking="disabled",
        )
    except (ModelUnavailable, RuntimeError, ValueError):
        return None
    raw = (reply.text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", raw).strip()
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, list):
        return None
    out: list[dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, Mapping) or not item.get("method") or not item.get("path"):
            continue
        method = str(item["method"]).upper()
        cat = str(item.get("category") or "positive").lower()
        out.append(
            {
                "id": f"case_{uuid.uuid4().hex[:8]}",
                "operation_id": str(item.get("operation_id") or ""),
                "name": str(item.get("name") or f"{method} {item['path']}"),
                "category": cat if cat in _VALID_CATEGORIES else "positive",
                "method": method,
                "path": str(item["path"]),
                "headers": dict(item.get("headers") or {}) if isinstance(item.get("headers"), Mapping) else {},
                "query_params": dict(item.get("query_params") or {})
                if isinstance(item.get("query_params"), Mapping)
                else {},
                "body": item.get("body"),
                "requires_auth": bool(item.get("requires_auth", False)),
                "is_write": bool(item.get("is_write", method in _WRITE_METHODS)),
                "depends_on": list(item.get("depends_on") or []) if isinstance(item.get("depends_on"), list) else [],
                "extract": dict(item.get("extract") or {}) if isinstance(item.get("extract"), Mapping) else {},
                "assertions": list(item.get("assertions") or [{"type": "status_in", "expected": [200]}]),
                "enabled": True,
            }
        )
    return out or None


def generate_test_cases(
    project: Mapping[str, Any],
    *,
    operation_ids: Sequence[str] = (),
    categories: Sequence[str] = _VALID_CATEGORIES,
    custom_instructions: str = "",
    model: ModelPort | None = None,
    assembler: ContextAssembler | None = None,
) -> list[dict[str, Any]]:
    """批量生成 4 维 API 测试用例（优先调用 BYO-LLM，不可用时无缝回退契约生成器）。"""
    all_ops = list(project.get("operations") or ())
    selected = set(operation_ids)
    ops = [o for o in all_ops if not selected or str(o.get("operation_id")) in selected]
    cats = [c for c in categories if c in _VALID_CATEGORIES] or list(_VALID_CATEGORIES)
    if model is not None:
        project_id = str(project.get("id") or project.get("project_id") or "default")
        llm_cases = _try_llm_cases(
            ops,
            categories=cats,
            custom_instructions=custom_instructions,
            model=model,
            assembler=assembler,
            session_id=f"api_studio:{project_id}",
        )
        if llm_cases is not None:
            return llm_cases
    out: list[dict[str, Any]] = []
    for op in ops:
        out.extend(_build_deterministic_cases(op, cats))
    return out


def generate_flow_cases(
    project: Mapping[str, Any],
    *,
    goal: str = "",
    model: ModelPort | None = None,
    assembler: ContextAssembler | None = None,
) -> list[dict[str, Any]]:
    """生成端到端业务链路用例（认证前置 + 依赖串联 + 断言）。"""
    ops = [dict(o) for o in (project.get("operations") or ()) if isinstance(o, Mapping)]
    if not ops:
        return []
    if model is not None:
        prompt = json.dumps(
            {"goal": goal or "端到端业务链路验真", "operations": ops[:30]},
            ensure_ascii=False,
        )
        project_id = str(project.get("id") or project.get("project_id") or "default")
        system, prompt = resolve_model_prompt(
            assembler,
            session_id=f"api_studio:{project_id}",
            purpose="generate_flow",
            role_text="根据 OpenAPI 生成带 depends_on 与 extract 的端到端业务链路用例 JSON 数组。",
            prompt_text=prompt,
        )
        try:
            reply = model.complete(
                system=system,
                prompt=prompt,
                temperature=0.1,
            )
            cleaned = (reply.text or "").strip().strip("`").removeprefix("json").strip()
            parsed = json.loads(cleaned)
            if isinstance(parsed, list) and parsed:
                return [dict(c) for c in parsed if isinstance(c, Mapping)]
        except (ModelUnavailable, RuntimeError, ValueError):
            pass
    auth_ops = [
        o for o in ops if "auth" in str(o.get("path") or "").lower() or "login" in str(o.get("path") or "").lower()
    ]
    rest_ops = [o for o in ops if o not in auth_ops]
    cases: list[dict[str, Any]] = []
    for op in [*auth_ops, *rest_ops]:
        cases.extend(_build_deterministic_cases(op, ["positive"]))
    return cases


class ApiProjectStore:
    """API Studio 项目、用例集与运行历史持久化存储。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root) / "api_studio"
        self.projects_path = self.root / "projects.json"
        self._lock = threading.Lock()
        self._projects: dict[str, dict[str, Any]] = {
            str(x["id"]): dict(x) for x in _read_json(self.projects_path, []) if isinstance(x, Mapping) and x.get("id")
        }
        self._cases: dict[str, list[dict[str, Any]]] = {}
        self._runs: dict[str, list[dict[str, Any]]] = {}
        raw_index = _read_json(self.root / "run_index.json", {})
        self._run_index: dict[str, str] = dict(raw_index) if isinstance(raw_index, Mapping) else {}

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(p) for p in self._projects.values()]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            proj = self._projects.get(project_id)
            return dict(proj) if proj is not None else None

    def create_project(
        self,
        *,
        name: str,
        base_url: str = "",
        credential_id: str = "",
        service_id: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("项目名称不能为空")
        proj: dict[str, Any] = {
            "id": f"proj_{uuid.uuid4().hex[:8]}",
            "name": clean_name,
            "base_url": base_url.strip().rstrip("/"),
            "credential_id": credential_id.strip(),
            "service_id": service_id.strip(),
            "title": clean_name,
            "version": "",
            "servers": [],
            "operations": [],
            "compliance": None,
            "updated_at": _utc_now(),
        }
        with self._lock:
            self._projects[proj["id"]] = proj
            _atomic_write_json(self.projects_path, list(self._projects.values()))
        return dict(proj)

    def update_project(self, project_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            cur = self._projects.get(project_id)
            if cur is None:
                raise KeyError(project_id)
            updated = {**cur, **dict(patch), "id": project_id, "updated_at": _utc_now()}
            self._projects[project_id] = updated
            _atomic_write_json(self.projects_path, list(self._projects.values()))
            return dict(updated)

    def delete_project(self, project_id: str) -> bool:
        with self._lock:
            if project_id not in self._projects:
                return False
            del self._projects[project_id]
            self._cases.pop(project_id, None)
            self._runs.pop(project_id, None)
            _atomic_write_json(self.projects_path, list(self._projects.values()))
            for p in (self.root / f"cases_{project_id}.json", self.root / f"runs_{project_id}.json"):
                if p.is_file():
                    p.unlink()
            return True

    def get_cases(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock:
            if project_id not in self._cases:
                raw = _read_json(self.root / f"cases_{project_id}.json", [])
                self._cases[project_id] = [dict(x) for x in raw if isinstance(x, Mapping)]
            return [dict(c) for c in self._cases[project_id]]

    def save_cases(self, project_id: str, cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        cleaned = [dict(c) for c in cases]
        with self._lock:
            _atomic_write_json(self.root / f"cases_{project_id}.json", cleaned)
            self._cases[project_id] = cleaned
        return [dict(c) for c in cleaned]

    def _runs_of_unlocked(self, project_id: str) -> list[dict[str, Any]]:
        if project_id not in self._runs:
            raw = _read_json(self.root / f"runs_{project_id}.json", [])
            self._runs[project_id] = [dict(x) for x in raw if isinstance(x, Mapping)]
        return self._runs[project_id]

    def list_runs(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._runs_of_unlocked(project_id)]

    def save_run(self, run: Mapping[str, Any]) -> dict[str, Any]:
        pid = str(run.get("project_id") or "")
        rid = str(run.get("run_id") or "")
        entry = dict(run)
        with self._lock:
            runs = self._runs_of_unlocked(pid)
            replaced = False
            for idx, item in enumerate(runs):
                if item.get("run_id") == rid:
                    runs[idx] = entry
                    replaced = True
                    break
            if not replaced:
                runs.insert(0, entry)
            self._runs[pid] = runs[:100]
            _atomic_write_json(self.root / f"runs_{pid}.json", self._runs[pid])
            self._run_index[rid] = pid
            _atomic_write_json(self.root / "run_index.json", self._run_index)
        return dict(entry)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            pid = str(self._run_index.get(run_id) or "")
            if not pid:
                return None
            for item in self._runs_of_unlocked(pid):
                if item.get("run_id") == run_id:
                    return dict(item)
            return None
