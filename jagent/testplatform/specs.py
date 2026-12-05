"""V8 测试平台 · Spec 解析与本地存储。

支持 OpenAPI 3 / Swagger 2 / Postman Collection v2，统一产出
``OperationIndex``。不调用模型，不做测试断言。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

SPEC_ID_RE = re.compile(r"^spec_[a-f0-9]{12}$")
MAX_SPEC_CHARS = 2_000_000
MAX_OPERATIONS = 500
_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


class SpecError(ValueError):
    """Spec 内容或格式不合法。"""


def _data_root(root: str | Path) -> Path:
    return Path(root) / "testplatform"


def _spec_dir(root: str | Path, spec_id: str) -> Path:
    if not SPEC_ID_RE.match(spec_id):
        raise SpecError("spec_id 不合法。")
    return _data_root(root) / "specs" / spec_id


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _load_doc(content: str) -> dict[str, Any]:
    text = content.lstrip()
    if not text:
        raise SpecError("API 文档为空。")
    try:
        data = json.loads(content)
    except ValueError:
        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError as exc:
            raise SpecError(f"API 文档既不是 JSON 也不是 YAML：{exc}") from exc
    if not isinstance(data, dict):
        raise SpecError("API 文档顶层必须是对象。")
    return data


def _detect_format(data: dict[str, Any], given: str | None) -> str:
    if given:
        value = given.strip().lower()
        if value in {"openapi", "openapi3", "swagger", "swagger2", "postman", "postman2"}:
            return "swagger2" if value == "swagger" else ("postman2" if value == "postman" else value)
        raise SpecError(f"不支持的 format：{given!r}")
    if "openapi" in data:
        return "openapi3"
    if "swagger" in data:
        return "swagger2"
    if "info" in data and "item" in data:
        return "postman2"
    if "paths" in data:
        return "swagger2"
    raise SpecError("无法识别文档格式：需要 OpenAPI 3、Swagger 2 或 Postman Collection v2。")


def _slug(value: str, fallback: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return text[:64] or fallback


def _dedupe(base: str, used: set[str]) -> str:
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def _schema(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _openapi_operations(data: dict[str, Any], *, swagger: bool) -> list[dict[str, Any]]:  # noqa: C901
    paths = data.get("paths")
    if not isinstance(paths, dict):
        raise SpecError("文档缺少 paths。")
    base_path = str(data.get("basePath") or "") if swagger else ""
    used: set[str] = set()
    operations: list[dict[str, Any]] = []
    for raw_path, item in paths.items():
        if not isinstance(raw_path, str) or not isinstance(item, dict):
            continue
        path = raw_path if raw_path.startswith("/") else f"/{raw_path}"
        if base_path and not path.startswith(base_path.rstrip("/")):
            path = base_path.rstrip("/") + path
        for method in _HTTP_METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            operation_id = str(operation.get("operationId") or "").strip()
            if not operation_id:
                operation_id = f"{method}_{path.strip('/').replace('/', '_')}"
            step_id = _dedupe(_slug(operation_id, f"{method}_{len(operations)}"), used)
            parameters: list[dict[str, Any]] = []
            for parameter in operation.get("parameters") or []:
                if not isinstance(parameter, dict):
                    continue
                parameters.append(
                    {
                        "name": str(parameter.get("name") or ""),
                        "in": str(parameter.get("in") or ""),
                        "required": bool(parameter.get("required", False)),
                        "schema": _schema(parameter.get("schema")),
                    }
                )
            request_schema = None
            if isinstance(operation.get("requestBody"), dict):
                content = operation["requestBody"].get("content") or {}
                if isinstance(content, dict):
                    for media in content.values():
                        if isinstance(media, dict) and isinstance(media.get("schema"), dict):
                            request_schema = media["schema"]
                            break
            responses: dict[str, Any] = {}
            raw_responses = operation.get("responses")
            if isinstance(raw_responses, dict):
                for code, response in raw_responses.items():
                    if not isinstance(response, dict):
                        continue
                    schema = None
                    content = response.get("content")
                    if isinstance(content, dict):
                        for media in content.values():
                            if isinstance(media, dict) and isinstance(media.get("schema"), dict):
                                schema = media["schema"]
                                break
                    if schema is None and swagger:
                        schema = _schema(response.get("schema"))
                    responses[str(code)] = {"schema": schema, "description": str(response.get("description") or "")}
            operations.append(
                {
                    "operation_id": step_id,
                    "original_operation_id": operation_id,
                    "method": method.upper(),
                    "path": path,
                    "summary": str(operation.get("summary") or operation.get("description") or ""),
                    "parameters": parameters,
                    "request_schema": request_schema,
                    "responses": responses,
                    "security": operation.get("security") or data.get("security") or [],
                }
            )
            if len(operations) >= MAX_OPERATIONS:
                raise SpecError(f"operations 超过上限 {MAX_OPERATIONS}。")
    if not operations:
        raise SpecError("文档里没有可用的 HTTP operation。")
    return operations


def _postman_operations(data: dict[str, Any]) -> list[dict[str, Any]]:  # noqa: C901
    used: set[str] = set()
    operations: list[dict[str, Any]] = []

    def walk(items: Any, prefix: str) -> None:  # noqa: C901
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or prefix or "request")
            request = item.get("request")
            if isinstance(request, dict):
                method = str(request.get("method") or "GET").upper()
                raw_url = request.get("url")
                path = ""
                if isinstance(raw_url, str):
                    path = urlsplit(raw_url).path or "/"
                elif isinstance(raw_url, dict):
                    raw = raw_url.get("raw")
                    if isinstance(raw, str):
                        path = urlsplit(raw).path or "/"
                    elif isinstance(raw_url.get("path"), list):
                        path = "/" + "/".join(str(part) for part in raw_url["path"])
                if not path:
                    path = "/"
                headers: dict[str, str] = {}
                for header in request.get("header") or []:
                    if isinstance(header, dict) and header.get("key"):
                        headers[str(header["key"])] = str(header.get("value") or "")
                body = request.get("body")
                body_text = None
                if isinstance(body, dict):
                    raw = body.get("raw")
                    if isinstance(raw, str):
                        body_text = raw
                operation_id = _dedupe(_slug(name, f"request_{len(operations)}"), used)
                operations.append(
                    {
                        "operation_id": operation_id,
                        "original_operation_id": name,
                        "method": method,
                        "path": path,
                        "summary": str(item.get("description") or name),
                        "parameters": [],
                        "request_schema": None,
                        "responses": {},
                        "security": [],
                        "postman_headers": headers,
                        "postman_body": body_text,
                    }
                )
            walk(item.get("item"), name)

    walk(data.get("item"), "")
    if not operations:
        raise SpecError("Postman Collection 里没有 request。")
    return operations


def parse_document(content: str, *, format: str | None = None) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """返回 ``(format, operations, raw_doc_summary)``。"""
    if len(content) > MAX_SPEC_CHARS:
        raise SpecError(f"API 文档超过 {MAX_SPEC_CHARS} 字符上限。")
    data = _load_doc(content)
    kind = _detect_format(data, format)
    if kind == "postman2":
        operations = _postman_operations(data)
    else:
        operations = _openapi_operations(data, swagger=kind == "swagger2")
    info_raw = data.get("info")
    info: dict[str, Any] = info_raw if isinstance(info_raw, dict) else {}
    servers_raw = data.get("servers")
    servers = servers_raw if isinstance(servers_raw, list) else []
    summary = {
        "title": str(info.get("title") or ""),
        "version": str(info.get("version") or ""),
        "description": str(info.get("description") or ""),
        "base_path": str(data.get("basePath") or ""),
        "server_urls": [str(item.get("url") or "") for item in servers if isinstance(item, dict) and item.get("url")],
    }
    return kind, operations, summary


def ingest_spec(
    root: str | Path,
    *,
    content: str,
    name: str,
    env_id: str,
    business_rules: str = "",
    format: str | None = None,
) -> dict[str, Any]:
    kind, operations, summary = parse_document(content, format=format)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    spec_id = f"spec_{digest[:12]}"
    directory = _spec_dir(root, spec_id)
    meta = {
        "spec_id": spec_id,
        "name": name.strip() or summary.get("title") or spec_id,
        "env_id": env_id.strip(),
        "format": kind,
        "sha256": digest,
        "summary": summary,
        "operation_count": len(operations),
        "business_rules_file": "business_rules.md" if business_rules.strip() else "",
    }
    _atomic_write(directory / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    _atomic_write(
        directory / "operations.json",
        json.dumps({"operations": operations}, ensure_ascii=False, indent=2) + "\n",
    )
    _atomic_write(directory / "source.txt", content)
    if business_rules.strip():
        _atomic_write(directory / "business_rules.md", business_rules.strip() + "\n")
    return meta


def save_parsed_spec(
    root: str | Path,
    *,
    content: str,
    name: str,
    env_id: str,
    operations: list[dict[str, Any]],
    summary: dict[str, Any],
    format: str,
    business_rules: str = "",
) -> dict[str, Any]:
    """保存由人/LLM 解析出的 OperationIndex（用于非 OpenAPI 文档）。"""
    if not operations:
        raise SpecError("没有解析出可用 operation。")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    spec_id = f"spec_{digest[:12]}"
    directory = _spec_dir(root, spec_id)
    meta = {
        "spec_id": spec_id,
        "name": name.strip() or summary.get("title") or spec_id,
        "env_id": env_id.strip(),
        "format": format,
        "sha256": digest,
        "summary": summary,
        "operation_count": len(operations),
        "business_rules_file": "business_rules.md" if business_rules.strip() else "",
    }
    _atomic_write(directory / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    _atomic_write(
        directory / "operations.json",
        json.dumps({"operations": operations}, ensure_ascii=False, indent=2) + "\n",
    )
    _atomic_write(directory / "source.txt", content)
    if business_rules.strip():
        _atomic_write(directory / "business_rules.md", business_rules.strip() + "\n")
    return meta


def list_specs(root: str | Path) -> list[dict[str, Any]]:
    base = _data_root(root) / "specs"
    if not base.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or not SPEC_ID_RE.match(entry.name):
            continue
        try:
            meta = json.loads((entry / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            rows.append(meta)
    return rows


def get_spec(root: str | Path, spec_id: str) -> dict[str, Any]:
    directory = _spec_dir(root, spec_id)
    try:
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpecError(f"没有找到 Spec {spec_id}。") from exc
    if not isinstance(meta, dict):
        raise SpecError(f"Spec {spec_id} 元数据不合法。")
    return meta


def get_operations(root: str | Path, spec_id: str) -> list[dict[str, Any]]:
    get_spec(root, spec_id)
    path = _spec_dir(root, spec_id) / "operations.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpecError(f"Spec {spec_id} 的 operations 不可读。") from exc
    operations = data.get("operations") if isinstance(data, dict) else None
    return operations if isinstance(operations, list) else []


def get_business_rules(root: str | Path, spec_id: str) -> str:
    meta = get_spec(root, spec_id)
    name = str(meta.get("business_rules_file") or "")
    if not name:
        return ""
    path = _spec_dir(root, spec_id) / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def update_business_rules(root: str | Path, spec_id: str, text: str) -> dict[str, Any]:
    """人工编辑业务规则；这是 V8 测试平台里人维护的主要输入。"""
    meta = get_spec(root, spec_id)
    directory = _spec_dir(root, spec_id)
    name = "business_rules.md"
    path = directory / name
    if text.strip():
        _atomic_write(path, text.strip() + "\n")
        meta["business_rules_file"] = name
    else:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        meta["business_rules_file"] = ""
    _atomic_write(directory / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return meta


def delete_spec(root: str | Path, spec_id: str) -> None:
    directory = _spec_dir(root, spec_id)
    if not directory.is_dir():
        raise SpecError(f"没有找到 Spec {spec_id}。")
    for child in directory.iterdir():
        child.unlink()
    directory.rmdir()
