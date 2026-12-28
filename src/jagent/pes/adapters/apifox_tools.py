"""确定性 Apifox 目录递归导出工具（`apifox.export_folder`）。

把原本需要模型多次 `discoverMethods` → `readMethod` → 递归目录 → `code_runner`
转格式的脆弱长链路，收敛为一次确定性工具调用：
1. 自动识别已启用的 Apifox MCP 服务（复用其共享凭据与自定义请求头）；
2. 若指定 `folder_id`，自动拉取目录树并 BFS 递归全部子目录，跳过无接口的空节点；
3. 汇总去重后按 `.json` 或 `.md` 落盘到当前会话工作区，并返回精简样本供大模型汇报。
"""

from __future__ import annotations

import json
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..contracts import (
    Idempotency,
    Provenance,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ..environments import EnvironmentStore
from ..harness.registry import ToolBundle
from .mcp import MCPClient, MCPError, extract_mcp_result

APIFOX_EXPORT_TOOL = "apifox.export_folder"
DEFAULT_SCAN_WORKERS = 6

APIFOX_EXPORT_ARGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["project_id"],
    "properties": {
        "project_id": {"type": "integer", "description": "Apifox 数字项目 ID"},
        "folder_id": {
            "type": "integer",
            "description": "可选目录 ID；传入后自动递归拉取该目录及其所有子目录下的接口",
        },
        "output_path": {
            "type": "string",
            "description": "工作区输出路径（默认 apifox_endpoints.md；支持 .md 或 .json）",
        },
        "env_id": {
            "type": "string",
            "description": "可选 MCP 服务 ID（默认自动匹配已启用的 Apifox 服务）",
        },
        "max_folders": {
            "type": "integer",
            "description": "最多扫描子目录数量（默认 30，范围 1..100）",
        },
    },
}

APIFOX_EXPORT_SPEC = ToolSpec(
    name=APIFOX_EXPORT_TOOL,
    version="1",
    args_schema=APIFOX_EXPORT_ARGS_SCHEMA,
    side_effect=SideEffect.REVERSIBLE,
    idempotency=Idempotency.NATURAL,
    error_codes=("invalid_args", "sandbox_denied", "not_found", "tool_exception"),
    timeout_s=90.0,
    readonly=False,
    description=(
        "Recursively fetch HTTP endpoints from an Apifox project/folder via the configured Apifox MCP "
        "and save them as Markdown or JSON inside the workspace."
    ),
    observations=("ok", "output_path", "bytes", "total", "folders_scanned", "sample_endpoints"),
    observation_provenance={
        "ok": Provenance.SELF_REPORTED,
        "output_path": Provenance.DATA,
        "bytes": Provenance.DATA,
        "total": Provenance.DATA,
        "folders_scanned": Provenance.DATA,
        "sample_endpoints": Provenance.DATA,
    },
)


def _safe_output_path(workspace: Path, raw: Any) -> Path:
    text = str(raw or "apifox_endpoints.md").strip()
    if not text:
        raise ValueError("output_path 不能为空")
    candidate = Path(text)
    if candidate.is_absolute():
        raise PermissionError(f"path {text!r} must be workspace-relative")
    resolved = (workspace / candidate).resolve()
    root = workspace.resolve()
    if resolved == root or root not in resolved.parents:
        raise PermissionError(f"path {text!r} escapes workspace")
    return resolved


def _find_apifox_server(environments: EnvironmentStore, env_id: str) -> Any:
    if env_id:
        server = environments.server_of(env_id)
        if server is None:
            raise LookupError(f"未找到 MCP 服务：{env_id}")
        return server
    for server in environments.servers():
        if "apifox" in server.name.lower() or "apifox.com" in server.url.lower():
            return server
    raise LookupError("未找到已启用的 Apifox MCP 服务，请先在「工具与 MCP」配置并启用。")


def _call_read_method(client: MCPClient, method: str, params: dict[str, Any], *, timeout: float) -> Any:
    raw = client.call("readMethod", {"method": method, "params": params}, timeout=timeout)
    ok, payload, error_code, error_message = extract_mcp_result(raw)
    if not ok:
        raise MCPError(error_message or f"MCP readMethod failed: {method}", error_code=error_code or "tool_exception")
    return payload


def _child_folder_ids(node: dict[str, Any] | None) -> list[int]:
    if not isinstance(node, dict) or not isinstance(node.get("children"), list):
        return []
    ids: list[int] = []
    for tok in node["children"]:
        text = str(tok)
        if text.startswith("apiDetailFolder."):
            try:
                ids.append(int(text.split(".", 1)[1]))
            except ValueError:
                continue
    return ids


def _collect_target_folders(
    folders: list[dict[str, Any]],
    root_folder_id: int,
    max_folders: int,
) -> tuple[list[int], dict[int, str]]:
    by_id: dict[int, dict[str, Any]] = {}
    children_by_parent: dict[int, list[int]] = {}
    names: dict[int, str] = {}
    for row in folders:
        fid = row.get("id")
        if not isinstance(fid, int):
            continue
        by_id[fid] = row
        names[fid] = str(row.get("name") or fid)
        pid = row.get("parentId")
        if isinstance(pid, int):
            children_by_parent.setdefault(pid, []).append(fid)

    queue: deque[int] = deque([root_folder_id])
    visited: set[int] = set()
    scan_ids: list[int] = []
    while queue and len(scan_ids) < max_folders:
        fid = queue.popleft()
        if fid in visited:
            continue
        visited.add(fid)
        node = by_id.get(fid)
        child_tokens = node.get("children") if isinstance(node, dict) else None
        if (
            not isinstance(child_tokens, list)
            or not child_tokens
            or any(str(c).startswith("apiDetail.") for c in child_tokens)
        ):
            scan_ids.append(fid)
        for sub_id in [*children_by_parent.get(fid, ()), *_child_folder_ids(node)]:
            if sub_id not in visited:
                queue.append(sub_id)
    return scan_ids or [root_folder_id], names


def _render_markdown(
    *,
    project_id: int,
    folder_id: int | None,
    endpoints: list[dict[str, Any]],
    folder_names: dict[int, str],
) -> str:
    lines = [
        f"# Apifox 接口清单（项目 `{project_id}`" + (f" · 目录 `{folder_id}`" if folder_id is not None else "") + "）",
        "",
        f"共导出 **{len(endpoints)}** 条接口。",
        "",
        "| ID | 方法 | 路径 | 名称 | 目录 |",
        "|---|---|---|---|---|",
    ]
    for ep in endpoints:
        eid = ep.get("id", "")
        method = str(ep.get("method") or "").upper()
        path = str(ep.get("path") or "")
        name = str(ep.get("name") or "").replace("|", "\\|")
        fid = ep.get("folderId")
        fname = folder_names.get(fid, str(fid or "")) if isinstance(fid, int) else ""
        lines.append(f"| `{eid}` | `{method}` | `{path}` | {name} | {fname} |")
    return "\n".join(lines) + "\n"


def _brief_endpoint(ep: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": ep.get("id"),
        "name": ep.get("name", ""),
        "method": str(ep.get("method") or "").upper(),
        "path": ep.get("path", ""),
        "folderId": ep.get("folderId"),
    }


def _fetch_folder_items(
    client: MCPClient,
    *,
    project_id: int,
    folder_id: int,
    timeout: float,
) -> list[dict[str, Any]]:
    page_data = _call_read_method(
        client,
        "listEndpoints",
        {"projectId": project_id, "folderId": folder_id, "page": 1, "pageSize": 100},
        timeout=timeout,
    )
    items = page_data.get("items", []) if isinstance(page_data, dict) else []
    return [ep for ep in items if isinstance(ep, dict)]


def _fetch_endpoints(
    client: MCPClient,
    *,
    project_id: int,
    folder_id: int | None,
    max_folders: int,
    timeout: float,
) -> tuple[list[dict[str, Any]], list[int], dict[int, str]]:
    if folder_id is None:
        page_data = _call_read_method(
            client,
            "listEndpoints",
            {"projectId": project_id, "page": 1, "pageSize": 100},
            timeout=timeout,
        )
        items = page_data.get("items", []) if isinstance(page_data, dict) else []
        return [ep for ep in items if isinstance(ep, dict)], [], {}

    raw_folders = _call_read_method(client, "listEndpointFolders", {"projectId": project_id}, timeout=timeout)
    folder_list = [f for f in raw_folders if isinstance(f, dict)] if isinstance(raw_folders, list) else []
    scan_ids, folder_names = _collect_target_folders(folder_list, folder_id, max_folders)
    if len(scan_ids) <= 1:
        batches = [
            _fetch_folder_items(client, project_id=project_id, folder_id=fid, timeout=timeout) for fid in scan_ids
        ]
    else:
        with ThreadPoolExecutor(max_workers=min(DEFAULT_SCAN_WORKERS, len(scan_ids))) as pool:
            futures = [
                pool.submit(_fetch_folder_items, client, project_id=project_id, folder_id=fid, timeout=timeout)
                for fid in scan_ids
            ]
            batches = [future.result() for future in futures]

    endpoints: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for items in batches:
        for ep in items:
            dedup = str(ep.get("id") or f"{ep.get('method')}:{ep.get('path')}")
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                endpoints.append(ep)
    return endpoints, scan_ids, folder_names


def _execute_export(
    environments: EnvironmentStore, args: dict[str, Any], workspace: Path, timeout: float
) -> ToolResult:
    project_id = args.get("project_id")
    if isinstance(project_id, bool) or not isinstance(project_id, int) or project_id <= 0:
        return ToolResult(ok=False, error_code="invalid_args", error_message="project_id 必须是正整数")
    raw_folder = args.get("folder_id")
    folder_id: int | None = None
    if raw_folder is not None:
        if isinstance(raw_folder, bool) or not isinstance(raw_folder, int) or raw_folder <= 0:
            return ToolResult(ok=False, error_code="invalid_args", error_message="folder_id 必须是正整数")
        folder_id = raw_folder

    raw_max = args.get("max_folders", 30)
    max_folders = max(1, min(100, int(raw_max) if isinstance(raw_max, int) and not isinstance(raw_max, bool) else 30))
    env_id = str(args.get("env_id") or "").strip()

    try:
        out_path = _safe_output_path(workspace, args.get("output_path"))
    except ValueError as exc:
        return ToolResult(ok=False, error_code="invalid_args", error_message=str(exc))
    except PermissionError as exc:
        return ToolResult(ok=False, error_code="sandbox_denied", error_message=str(exc))

    try:
        server = _find_apifox_server(environments, env_id)
    except LookupError as exc:
        return ToolResult(ok=False, error_code="not_found", error_message=str(exc))

    step_timeout = min(30.0, timeout) if timeout > 0 else 30.0
    try:
        with MCPClient(
            server.url,
            server.api_key,
            timeout=step_timeout,
            auth_type=server.auth_type,
            headers=server.headers,
            resolved_auth=server.resolved_auth,
        ) as client:
            client.initialize(timeout=step_timeout)
            endpoints, scanned, folder_names = _fetch_endpoints(
                client,
                project_id=project_id,
                folder_id=folder_id,
                max_folders=max_folders,
                timeout=step_timeout,
            )
    except MCPError as exc:
        return ToolResult(ok=False, error_code=exc.error_code, error_message=str(exc))

    if out_path.is_dir():
        return ToolResult(ok=False, error_code="invalid_args", error_message="output_path 不能是目录")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rendered = (
        json.dumps(endpoints, ensure_ascii=False, indent=2)
        if out_path.suffix.lower() == ".json"
        else _render_markdown(
            project_id=project_id,
            folder_id=folder_id,
            endpoints=endpoints,
            folder_names=folder_names,
        )
    )
    out_path.write_text(rendered, encoding="utf-8")
    rel = out_path.relative_to(workspace.resolve()).as_posix()
    return ToolResult(
        ok=True,
        data={
            "output_path": rel,
            "bytes": len(rendered.encode("utf-8")),
            "total": len(endpoints),
            "folders_scanned": scanned,
            "sample_endpoints": [_brief_endpoint(ep) for ep in endpoints[:8]],
        },
    )


def build_apifox_export_bundle(environments: EnvironmentStore) -> ToolBundle:
    """构造 `apifox.export_folder` 工具包。"""

    def _run(args: dict[str, Any], workspace: Path, timeout: float) -> ToolResult:
        return _execute_export(environments, args, workspace, timeout)

    return ToolBundle(APIFOX_EXPORT_SPEC, _run)
