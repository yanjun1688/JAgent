"""确定性 pytest 测试执行与 JUnit XML 报告工具（`test.run_pytest`）。

职责：
1. 在当前会话工作区内执行指定的 `pytest` 测试文件或目录；
2. 可选通过 `credential_id` 从共享凭据库安全注入 `TARGET_*` 环境变量，密钥永不进 Prompt；
3. 解析 JUnit XML 输出不可伪造的结构化用例结果（通过/失败/耗时/断言信息），并落盘 Markdown 测试报告。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ..auth import CredentialStore
from ..contracts import (
    Idempotency,
    Provenance,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ..harness.registry import ToolBundle

PYTEST_RUNNER_TOOL = "test.run_pytest"

PYTEST_RUNNER_ARGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["target"],
    "properties": {
        "target": {
            "type": "string",
            "description": "工作区内的测试文件或目录相对路径（例如 test_api.py）",
        },
        "base_url": {
            "type": "string",
            "description": "可选被测服务基地址，将作为 TARGET_BASE_URL 注入测试进程",
        },
        "credential_id": {
            "type": "string",
            "description": "可选共享凭据 ID，解析后注入 TARGET_AUTH_* 环境变量（密钥不外泄）",
        },
        "report_path": {
            "type": "string",
            "description": "测试报告 Markdown 输出路径（默认 test_report.md）",
        },
    },
}

PYTEST_RUNNER_SPEC = ToolSpec(
    name=PYTEST_RUNNER_TOOL,
    version="1",
    args_schema=PYTEST_RUNNER_ARGS_SCHEMA,
    side_effect=SideEffect.IRREVERSIBLE,
    idempotency=Idempotency.NONE,
    error_codes=("invalid_args", "sandbox_denied", "not_found", "timeout", "tool_exception"),
    timeout_s=120.0,
    readonly=False,
    description=(
        "Execute pytest on a workspace test file/directory with optional TARGET_BASE_URL and shared "
        "credential injection, returning structured per-case JUnit XML results and a Markdown report."
    ),
    observations=(
        "ok",
        "total",
        "passed",
        "failed",
        "errors",
        "skipped",
        "passed_all",
        "duration_s",
        "report_path",
        "cases",
    ),
    observation_provenance={
        "ok": Provenance.SELF_REPORTED,
        "total": Provenance.DATA,
        "passed": Provenance.DATA,
        "failed": Provenance.DATA,
        "errors": Provenance.DATA,
        "skipped": Provenance.DATA,
        "passed_all": Provenance.DATA,
        "duration_s": Provenance.DATA,
        "report_path": Provenance.DATA,
        "cases": Provenance.DATA,
    },
)


def _safe_ws_path(workspace: Path, raw: Any, *, field_name: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ValueError(f"{field_name} 不能为空")
    candidate = Path(text)
    if candidate.is_absolute():
        raise PermissionError(f"{field_name} {text!r} must be workspace-relative")
    resolved = (workspace / candidate).resolve()
    root = workspace.resolve()
    if resolved == root or root not in resolved.parents:
        raise PermissionError(f"{field_name} {text!r} escapes workspace")
    return resolved


def _redact(text: str, secret: str) -> str:
    if not secret or not text:
        return text
    return text.replace(secret, "***")


def _build_env(
    credentials: CredentialStore,
    base_url: str,
    credential_id: str,
) -> tuple[dict[str, str], str]:
    env = dict(os.environ)
    secret = ""
    if base_url:
        env["TARGET_BASE_URL"] = base_url
    if credential_id:
        auth = credentials.resolve(credential_id)
        if auth is None:
            raise LookupError(f"未找到共享凭据：{credential_id}")
        secret = auth.secret
        env["TARGET_AUTH_SCHEME"] = auth.scheme
        if auth.scheme == "bearer" and auth.secret:
            env["TARGET_AUTH_HEADER"] = "Authorization"
            env["TARGET_AUTH_VALUE"] = f"Bearer {auth.secret}"
        elif auth.scheme == "header" and auth.secret:
            env["TARGET_AUTH_HEADER"] = auth.header_name or "X-api-key"
            env["TARGET_AUTH_VALUE"] = auth.secret
        elif auth.scheme == "query" and auth.secret:
            env["TARGET_AUTH_PARAM"] = auth.param_name or "key"
            env["TARGET_AUTH_SECRET"] = auth.secret
        elif auth.scheme == "basic":
            env["TARGET_AUTH_USERNAME"] = auth.username
            env["TARGET_AUTH_SECRET"] = auth.secret
    return env, secret


def _parse_junit(xml_path: Path, secret: str) -> dict[str, Any]:
    tree = ET.parse(xml_path)  # noqa: S314 - 解析本地 pytest 生成的 JUnit XML
    root = tree.getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    total = passed = failed = errors = skipped = 0
    duration_s = 0.0
    cases: list[dict[str, Any]] = []

    for suite in suites:
        duration_s += float(suite.attrib.get("time") or 0.0)
        for tc in suite.findall("testcase"):
            total += 1
            name = tc.attrib.get("name", "")
            classname = tc.attrib.get("classname", "")
            dur_ms = int(float(tc.attrib.get("time") or 0.0) * 1000)
            failure = tc.find("failure")
            error = tc.find("error")
            skip = tc.find("skipped")
            if failure is not None:
                status = "failed"
                failed += 1
                msg = failure.attrib.get("message") or (failure.text or "")
            elif error is not None:
                status = "error"
                errors += 1
                msg = error.attrib.get("message") or (error.text or "")
            elif skip is not None:
                status = "skipped"
                skipped += 1
                msg = skip.attrib.get("message") or ""
            else:
                status = "passed"
                passed += 1
                msg = ""
            cases.append(
                {
                    "name": name,
                    "classname": classname,
                    "status": status,
                    "duration_ms": dur_ms,
                    "message": _redact(msg.strip()[:400], secret),
                }
            )
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "passed_all": total > 0 and failed == 0 and errors == 0,
        "duration_s": round(duration_s, 3),
        "cases": cases,
    }


def _render_report(target: str, parsed: dict[str, Any]) -> str:
    lines = [
        f"# Pytest 测试报告（`{target}`）",
        "",
        (
            f"- 总计：**{parsed['total']}** | 通过：**{parsed['passed']}** | "
            f"失败：**{parsed['failed']}** | 错误：**{parsed['errors']}** | "
            f"跳过：**{parsed['skipped']}** | 耗时：{parsed['duration_s']}s"
        ),
        "",
        "| 用例 | 状态 | 耗时(ms) | 说明 |",
        "|---|---|---|---|",
    ]
    for c in parsed["cases"]:
        msg = str(c["message"]).replace("\n", " ").replace("|", "\\|")
        lines.append(f"| `{c['name']}` | `{c['status']}` | {c['duration_ms']} | {msg or '—'} |")
    return "\n".join(lines) + "\n"


def build_pytest_runner_bundle(credentials: CredentialStore) -> ToolBundle:
    """构造 `test.run_pytest` 工具包。"""

    def _run(args: dict[str, Any], workspace: Path, timeout: float) -> ToolResult:
        try:
            target_path = _safe_ws_path(workspace, args.get("target"), field_name="target")
            report_path = _safe_ws_path(
                workspace,
                args.get("report_path") or "test_report.md",
                field_name="report_path",
            )
        except ValueError as exc:
            return ToolResult(ok=False, error_code="invalid_args", error_message=str(exc))
        except PermissionError as exc:
            return ToolResult(ok=False, error_code="sandbox_denied", error_message=str(exc))

        if not target_path.exists():
            return ToolResult(
                ok=False,
                error_code="not_found",
                error_message=f"target {args.get('target')!r} does not exist",
            )

        base_url = str(args.get("base_url") or "").strip()
        credential_id = str(args.get("credential_id") or "").strip()
        try:
            env, secret = _build_env(credentials, base_url, credential_id)
        except LookupError as exc:
            return ToolResult(ok=False, error_code="not_found", error_message=str(exc))

        run_timeout = float(timeout) if timeout > 0 else 120.0
        with tempfile.TemporaryDirectory(prefix="jagent_junit_") as tmp_dir:
            xml_path = Path(tmp_dir) / "junit.xml"
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                str(target_path),
                "-q",
                "--tb=short",
                f"--junitxml={xml_path}",
            ]
            try:
                proc = subprocess.run(  # noqa: S603 - 固定参数列表执行 pytest，不走 shell
                    cmd,
                    cwd=str(workspace),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=run_timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return ToolResult(
                    ok=False,
                    error_code="timeout",
                    error_message=f"pytest exceeded timeout ({run_timeout:.1f}s)",
                )

            if not xml_path.is_file():
                err = _redact((proc.stderr or proc.stdout or "").strip()[-800:], secret)
                return ToolResult(
                    ok=False,
                    error_code="tool_exception",
                    error_message=f"pytest failed to produce JUnit XML (exit={proc.returncode}): {err}",
                    exit_code=proc.returncode,
                )
            try:
                parsed = _parse_junit(xml_path, secret)
            except (ET.ParseError, ValueError, OSError) as exc:
                return ToolResult(
                    ok=False,
                    error_code="tool_exception",
                    error_message=f"failed to parse JUnit XML: {type(exc).__name__}: {exc}",
                    exit_code=proc.returncode,
                )

        if proc.returncode >= 2 or parsed["total"] == 0:
            err = _redact((proc.stderr or proc.stdout or "").strip()[-800:], secret)
            return ToolResult(
                ok=False,
                error_code="tool_exception",
                error_message=f"pytest collection/runtime error (exit={proc.returncode}): {err}",
                exit_code=proc.returncode,
            )

        rel_target = target_path.relative_to(workspace.resolve()).as_posix()
        rel_report = report_path.relative_to(workspace.resolve()).as_posix()
        if report_path.is_dir():
            return ToolResult(
                ok=False,
                error_code="invalid_args",
                error_message=f"report_path {rel_report!r} is a directory",
            )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(_render_report(rel_target, parsed), encoding="utf-8")

        return ToolResult(
            ok=True,
            exit_code=proc.returncode,
            data={
                **parsed,
                "report_path": rel_report,
            },
        )

    return ToolBundle(PYTEST_RUNNER_SPEC, _run)
