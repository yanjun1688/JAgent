"""ego-lite (`ego-browser` CLI) 的 Streamable HTTP MCP 桥接服务。"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any

import uvicorn
from fastapi import FastAPI, Request

PROTOCOL_VERSION = "2025-06-18"
DEFAULT_TIMEOUT_S = 30.0
MAX_TIMEOUT_S = 120.0
_MAX_OUTPUT_CHARS = 32_000


@dataclass(frozen=True)
class EgoExecResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False

    def to_data(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
        }


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],  # noqa: S607
            capture_output=True,
            check=False,
        )
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()


def _clip(text: str) -> str:
    if len(text) <= _MAX_OUTPUT_CHARS:
        return text
    return text[:_MAX_OUTPUT_CHARS] + "\n... [truncated]"


def _resolve_binary(explicit: str | None) -> str | None:
    candidate = (explicit or os.environ.get("EGO_BROWSER_BIN") or "").strip()
    if candidate:
        return candidate
    return shutil.which("ego-browser")


class EgoCliRunner:
    """封装本机 `ego-browser` CLI 子进程调用（支持环境变量与超时强杀）。"""

    def __init__(self, *, binary: str | None = None) -> None:
        self._explicit_binary = binary

    def _exec(self, args: list[str], *, stdin_text: str | None, timeout_s: float) -> EgoExecResult:
        binary = _resolve_binary(self._explicit_binary)
        if not binary:
            return EgoExecResult(
                ok=False,
                exit_code=-1,
                stdout="",
                stderr="ego-browser CLI not found in PATH or EGO_BROWSER_BIN",
                duration_ms=0,
            )
        timeout = max(0.1, min(float(timeout_s), MAX_TIMEOUT_S))
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "shell": False,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        started = time.monotonic()
        try:
            proc = subprocess.Popen([binary, *args], **popen_kwargs)  # noqa: S603
        except OSError as exc:
            return EgoExecResult(ok=False, exit_code=-1, stdout="", stderr=str(exc), duration_ms=0)
        timed_out = False
        try:
            stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_tree(proc)
            stdout, stderr = proc.communicate()
        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        code = proc.returncode if proc.returncode is not None else -1
        if timed_out and code == 0:
            code = -1
        return EgoExecResult(
            ok=(not timed_out and code == 0),
            exit_code=int(code),
            stdout=_clip(stdout or ""),
            stderr=_clip(stderr or ""),
            duration_ms=duration_ms,
            timed_out=timed_out,
        )

    def run_skill(self, *, timeout_s: float = 15.0) -> EgoExecResult:
        return self._exec(["skill"], stdin_text=None, timeout_s=timeout_s)

    def run_eval(self, script: str, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> EgoExecResult:
        return self._exec(["nodejs"], stdin_text=script, timeout_s=timeout_s)


def _tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": "ego_skill",
            "version": "1",
            "description": "获取 ego-browser 官方 JavaScript API 使用说明与最佳实践（只读）。",
            "sideEffect": "none",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "ego_eval",
            "version": "1",
            "description": (
                "在 ego-lite 隔离后台 Space 中执行可执行的 JavaScript 自动化脚本（禁止填自然语言！）。"
                "幂等获取 Space（防重试报错）：let task; try { task = await useTaskSpace('name'); } "
                "catch { task = await createTaskSpace('name'); } const page = task.page('p1'); "
                "重型 SPA 容错导航：try { await page.goto('https://...'); } catch (e) { "
                "if (!String(e).includes('PageNavigationTimeoutError')) throw e; } "
                "操作选择器仅支持非空字符串（无 page.locator()）：page.click('@152')、"
                "page.click(\"loc=role:button[name='发送']\")、page.fill('@21', '文本')。"
                "重型页面首次请用 (await page.snapshot()).split('\\n').filter(...) 过滤关键行"
                "（勿首次盲传 subtree；拿到真实 '@数字' ref 后才可用 scope:'subtree'）。"
                "多步交互中途勿调 task.finish()，全部完成后再调 await task.finish({ keep: [] });"
            ),
            "sideEffect": "irreversible",
            "inputSchema": {
                "type": "object",
                "required": ["script"],
                "properties": {
                    "script": {
                        "type": "string",
                        "description": "可执行的 Node.js/ego JavaScript 代码（严禁填中文指令或自然语言）",
                    },
                    "timeout_s": {"type": "number", "description": "执行超时秒数（默认 30，最大 120）"},
                },
            },
        },
    ]


def _tool_result_payload(res: EgoExecResult) -> dict[str, Any]:
    data = res.to_data()
    text = res.stdout if res.ok else (res.stderr or res.stdout or f"ego-browser failed (exit={res.exit_code})")
    return {
        "isError": not res.ok,
        "content": [{"type": "text", "text": text}],
        "structuredContent": {"code": 0 if res.ok else 1, "message": "" if res.ok else text, "data": data},
    }


def _call_tool(runner: EgoCliRunner, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
    name = str(params.get("name") or "").strip()
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "arguments must be an object"}}
    if name == "ego_skill":
        res = runner.run_skill()
        return {"jsonrpc": "2.0", "id": req_id, "result": _tool_result_payload(res)}
    if name == "ego_eval":
        script = args.get("script")
        if not isinstance(script, str) or not script.strip():
            err = EgoExecResult(
                ok=False,
                exit_code=-1,
                stdout="",
                stderr="script must be a non-empty string",
                duration_ms=0,
            )
            return {"jsonrpc": "2.0", "id": req_id, "result": _tool_result_payload(err)}
        raw_timeout = args.get("timeout_s", DEFAULT_TIMEOUT_S)
        is_num = isinstance(raw_timeout, (int, float)) and not isinstance(raw_timeout, bool)
        timeout_s = float(raw_timeout) if is_num else DEFAULT_TIMEOUT_S
        res = runner.run_eval(script, timeout_s=timeout_s)
        return {"jsonrpc": "2.0", "id": req_id, "result": _tool_result_payload(res)}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown tool: {name}"}}


def handle_jsonrpc(runner: EgoCliRunner, payload: dict[str, Any]) -> dict[str, Any]:
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "ego-mcp", "version": "1"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_specs()}}
    if method == "tools/call":
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "params must be an object"}}
        return _call_tool(runner, params, req_id)
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method: {method}"}}


def create_ego_mcp_app(runner: EgoCliRunner | None = None) -> FastAPI:
    active_runner = runner or EgoCliRunner()
    api = FastAPI(title="ego-mcp", docs_url=None, openapi_url=None)

    @api.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "ego-mcp", "binary": _resolve_binary(active_runner._explicit_binary) or ""}

    @api.post("/mcp")
    async def mcp_endpoint(request: Request) -> dict[str, Any]:
        try:
            raw = await request.json()
        except ValueError:
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if not isinstance(raw, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        return await asyncio.to_thread(handle_jsonrpc, active_runner, raw)

    return api


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Streamable HTTP MCP bridge for ego-browser.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8932)
    parser.add_argument("--binary", default=None)
    args = parser.parse_args(argv)
    uvicorn.run(
        create_ego_mcp_app(EgoCliRunner(binary=args.binary)),
        host=args.host,
        port=args.port,
        log_level="warning",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
