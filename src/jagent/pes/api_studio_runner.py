"""API Studio 受控执行引擎：Plan-as-Contract、写审批门禁、EventStore 审计账本、单步分叉重跑与 AI 诊断。"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from .api_studio import ApiProjectStore
from .auth import CredentialStore, apply_auth
from .contracts import EventType, digest_of
from .harness.store import EventStore, replay_digest
from .harness.writer import Writer
from .ports import ModelPort, ModelUnavailable

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_json_path(data: Any, expr: str) -> Any:
    path = expr.strip()
    if path.startswith("$."):
        path = path[2:]
    elif path.startswith("$"):
        path = path[1:]
    cur = data
    for part in [p for p in path.split(".") if p]:
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _subst_vars(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        full = _VAR_RE.fullmatch(value.strip())
        if full and full.group(1) in variables:
            return variables[full.group(1)]
        return _VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [_subst_vars(item, variables) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _subst_vars(v, variables) for k, v in value.items()}
    return value


def _redact(text: str, secrets: Sequence[str]) -> str:
    out = text
    for sec in secrets:
        if sec:
            out = out.replace(sec, "***")
    return out


def _eval_assertions(
    assertions: Sequence[Mapping[str, Any]],
    *,
    status_code: int,
    body_json: Any,
    latency_ms: int,
) -> list[str]:
    failures: list[str] = []
    for item in assertions:
        kind = str(item.get("type") or "")
        expected = item.get("expected")
        if kind == "status_in":
            allowed = [int(x) for x in expected] if isinstance(expected, list) else [int(expected or 200)]
            if status_code not in allowed:
                failures.append(f"状态码 {status_code} 不在期望 {allowed} 内")
        elif kind == "json_path_exists":
            val = _extract_json_path(body_json, str(item.get("path") or expected or ""))
            if val is None:
                failures.append(f"响应缺少字段 {item.get('path') or expected}")
        elif kind == "json_path_equals":
            actual = _extract_json_path(body_json, str(item.get("path") or ""))
            if actual != expected:
                failures.append(f"字段 {item.get('path')} 期望 {expected!r}，实际 {actual!r}")
        elif kind == "max_latency_ms":
            limit = int(expected or 5000)
            if latency_ms > limit:
                failures.append(f"耗时 {latency_ms}ms 超过阈值 {limit}ms")
    return failures


def build_execution_plan(
    cases: Sequence[Mapping[str, Any]],
    *,
    base_url: str,
    credential_id: str = "",
    require_write_approval: bool = True,
) -> list[dict[str, Any]]:
    """按依赖与只读/写操作生成可控预演计划（Plan-as-Contract）。"""
    enabled = [dict(c) for c in cases if c.get("enabled", True)]
    by_id = {str(c.get("id") or f"s{i}"): c for i, c in enumerate(enabled)}
    ordered: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _visit(cid: str) -> None:
        if cid in visited or cid not in by_id:
            return
        visited.add(cid)
        for dep in by_id[cid].get("depends_on") or ():
            _visit(str(dep))
        ordered.append(by_id[cid])

    # 让产出提取变量（如登录）的用例优先排在前面
    for cid, c in by_id.items():
        if c.get("extract"):
            _visit(cid)
    for cid in by_id:
        _visit(cid)

    steps: list[dict[str, Any]] = []
    for idx, c in enumerate(ordered):
        method = str(c.get("method") or "GET").upper()
        is_write = bool(c.get("is_write", method in _WRITE_METHODS))
        steps.append(
            {
                "step_index": idx,
                "step_id": f"t{idx + 1}",
                "case_id": str(c.get("id") or f"case_{idx + 1}"),
                "name": str(c.get("name") or f"{method} {c.get('path')}"),
                "category": str(c.get("category") or "positive"),
                "method": method,
                "path": str(c.get("path") or "/"),
                "base_url": base_url.strip().rstrip("/"),
                "credential_id": credential_id.strip(),
                "requires_auth": bool(c.get("requires_auth", False)),
                "headers": dict(c.get("headers") or {}) if isinstance(c.get("headers"), Mapping) else {},
                "query_params": dict(c.get("query_params") or {}) if isinstance(c.get("query_params"), Mapping) else {},
                "body": copy.deepcopy(c.get("body")),
                "extract": dict(c.get("extract") or {}) if isinstance(c.get("extract"), Mapping) else {},
                "assertions": list(c.get("assertions") or [{"type": "status_in", "expected": [200]}]),
                "is_write": is_write,
                "needs_approval": bool(require_write_approval and is_write),
                "approved": False,
                "status": "pending",
                "status_code": None,
                "latency_ms": 0,
                "response_excerpt": "",
                "failures": [],
                "extracted": {},
            }
        )
    return steps


class ApiStudioRunner:
    """API Studio 确定性执行器（复用 EventStore + CredentialStore + HITL + Fork）。"""

    def __init__(
        self,
        *,
        projects: ApiProjectStore,
        store: EventStore,
        credentials: CredentialStore,
    ) -> None:
        self.projects = projects
        self.store = store
        self.credentials = credentials

    def start_run(
        self,
        project_id: str,
        *,
        base_url: str,
        cases: Sequence[Mapping[str, Any]],
        credential_id: str = "",
        require_write_approval: bool = True,
        parent_run_id: str = "",
    ) -> dict[str, Any]:
        clean_base = base_url.strip().rstrip("/")
        if not clean_base.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        steps = build_execution_plan(
            cases,
            base_url=clean_base,
            credential_id=credential_id,
            require_write_approval=require_write_approval,
        )
        if not steps:
            raise ValueError("至少需要一条可执行的测试用例")

        run_id = f"apirun_{uuid.uuid4().hex[:10]}"
        session_id = f"api_studio:{project_id}"
        writer = Writer(self.store, session_id)
        writer.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "api_studio", "env": {"base_url": clean_base}},
        )
        frozen_plan = {
            "version": 1,
            "steps": [
                {"id": s["step_id"], "tool": f"http.{s['method'].lower()}", "args": {"path": s["path"]}} for s in steps
            ],
        }
        writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": frozen_plan, "version": 1, "plan_hash": digest_of(frozen_plan)},
            run_id=run_id,
        )

        run_doc: dict[str, Any] = {
            "run_id": run_id,
            "project_id": project_id,
            "session_id": session_id,
            "parent_run_id": parent_run_id,
            "base_url": clean_base,
            "credential_id": credential_id.strip(),
            "require_write_approval": require_write_approval,
            "status": "running",
            "cursor": 0,
            "vars": {},
            "steps": steps,
            "pending_approval": None,
            "diagnosis": "",
            "started_at": _utc_now(),
            "finished_at": "",
            "audit_digest": "",
        }
        return self._drive(run_doc, writer)

    def decide_run(self, run_id: str, *, decision: str) -> dict[str, Any]:
        run_doc = self.projects.get_run(run_id)
        if run_doc is None:
            raise KeyError(run_id)
        if run_doc.get("status") != "waiting_human" or not run_doc.get("pending_approval"):
            raise ValueError(f"运行 {run_id} 当前不在等待审批状态")

        pending = dict(run_doc["pending_approval"])
        idx = int(pending["step_index"])
        approved = decision in ("approve", "approved", "yes")
        writer = Writer.from_events(self.store, self.store.read(run_id=run_id))
        writer.emit(
            EventType.APPROVAL_RECEIVED,
            {"token": pending["token"], "decision": "approved" if approved else "rejected"},
            run_id=run_id,
        )
        writer.emit(
            EventType.APPROVAL_RESOLVED,
            {"token": pending["token"], "applied": approved},
            run_id=run_id,
        )
        if not approved:
            run_doc["steps"][idx]["status"] = "failed"
            run_doc["steps"][idx]["failures"] = ["人工审批拒绝执行该写操作"]
            run_doc["pending_approval"] = None
            return self._finish_run(run_doc, writer, status="failed", reason="approval_rejected")

        writer.emit(EventType.RUN_RESUMED, {"from_seq": self.store.max_seq()}, run_id=run_id)
        run_doc["steps"][idx]["approved"] = True
        run_doc["pending_approval"] = None
        run_doc["status"] = "running"
        return self._drive(run_doc, writer)

    def fork_run(
        self,
        run_id: str,
        *,
        from_step_index: int,
        overrides: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        orig = self.projects.get_run(run_id)
        if orig is None:
            raise KeyError(run_id)
        orig_steps = list(orig.get("steps") or ())
        if from_step_index < 0 or from_step_index >= len(orig_steps):
            raise ValueError(f"from_step_index 超出范围: {from_step_index}")

        new_id = f"apirun_{uuid.uuid4().hex[:10]}"
        session_id = str(orig.get("session_id") or f"api_studio:{orig.get('project_id')}")
        new_steps = copy.deepcopy(orig_steps)
        prefix_vars: dict[str, Any] = {}
        for i in range(from_step_index):
            prefix_vars.update(new_steps[i].get("extracted") or {})
        for i in range(from_step_index, len(new_steps)):
            new_steps[i]["status"] = "pending"
            new_steps[i]["status_code"] = None
            new_steps[i]["latency_ms"] = 0
            new_steps[i]["response_excerpt"] = ""
            new_steps[i]["failures"] = []
            new_steps[i]["extracted"] = {}
            new_steps[i]["approved"] = False

        if overrides:
            target = new_steps[from_step_index]
            for key in ("path", "headers", "query_params", "body", "assertions"):
                if key in overrides:
                    target[key] = copy.deepcopy(overrides[key])

        writer = Writer(self.store, session_id)
        writer.emit(
            EventType.RUN_STARTED,
            {
                "run_id": new_id,
                "kind": "api_studio_fork",
                "env": {"parent_run_id": run_id, "from_step": from_step_index},
            },
        )
        frozen_plan = {
            "version": 1,
            "steps": [
                {"id": s["step_id"], "tool": f"http.{s['method'].lower()}", "args": {"path": s["path"]}}
                for s in new_steps
            ],
        }
        writer.emit(
            EventType.PLAN_FROZEN,
            {"plan": frozen_plan, "version": 1, "plan_hash": digest_of(frozen_plan)},
            run_id=new_id,
        )
        run_doc: dict[str, Any] = {
            "run_id": new_id,
            "project_id": orig["project_id"],
            "session_id": session_id,
            "parent_run_id": run_id,
            "forked_from_step": from_step_index,
            "base_url": orig["base_url"],
            "credential_id": orig.get("credential_id", ""),
            "require_write_approval": bool(orig.get("require_write_approval", True)),
            "status": "running",
            "cursor": from_step_index,
            "vars": prefix_vars,
            "steps": new_steps,
            "pending_approval": None,
            "diagnosis": "",
            "started_at": _utc_now(),
            "finished_at": "",
            "audit_digest": "",
        }
        return self._drive(run_doc, writer)

    def _drive(self, run_doc: dict[str, Any], writer: Writer) -> dict[str, Any]:
        run_id = str(run_doc["run_id"])
        steps: list[dict[str, Any]] = run_doc["steps"]
        variables: dict[str, Any] = run_doc["vars"]
        cursor = int(run_doc.get("cursor") or 0)

        with httpx.Client(timeout=15.0) as client:
            while cursor < len(steps):
                step = steps[cursor]
                if step.get("needs_approval") and not step.get("approved"):
                    token = f"apv_{uuid.uuid4().hex[:8]}"
                    pending = {
                        "token": token,
                        "step_index": cursor,
                        "step_id": step["step_id"],
                        "name": step["name"],
                        "method": step["method"],
                        "url": f"{run_doc['base_url']}{_subst_vars(step['path'], variables)}",
                        "body_preview": json.dumps(_subst_vars(step.get("body"), variables), ensure_ascii=False)[:400],
                    }
                    writer.emit(
                        EventType.APPROVAL_REQUESTED,
                        {
                            "token": token,
                            "step_id": step["step_id"],
                            "payload_hash": digest_of(pending),
                            "expires_at": int(time.time()) + 300,
                        },
                        run_id=run_id,
                    )
                    writer.emit(
                        EventType.RUN_SUSPENDED,
                        {"at_step": step["step_id"], "reason": "write_approval_required"},
                        run_id=run_id,
                    )
                    run_doc["cursor"] = cursor
                    run_doc["status"] = "waiting_human"
                    run_doc["pending_approval"] = pending
                    return self.projects.save_run(run_doc)

                self._execute_step(client, run_doc, step, variables, writer)
                cursor += 1

        any_failed = any(s["status"] == "failed" for s in steps)
        return self._finish_run(
            run_doc,
            writer,
            status="failed" if any_failed else "completed",
            reason="assertion_failed" if any_failed else "",
        )

    def _execute_step(
        self,
        client: httpx.Client,
        run_doc: dict[str, Any],
        step: dict[str, Any],
        variables: dict[str, Any],
        writer: Writer,
    ) -> None:
        run_id = str(run_doc["run_id"])
        step_id = str(step["step_id"])
        writer.emit(
            EventType.STEP_STARTED,
            {"step_id": step_id, "attempt": 1, "idempotency_key": f"{run_id}:{step_id}"},
            run_id=run_id,
            step_id=step_id,
        )
        secrets: list[str] = []
        raw_url = f"{run_doc['base_url']}{_subst_vars(step['path'], variables)}"
        headers = dict(_subst_vars(step.get("headers") or {}, variables))
        params = dict(_subst_vars(step.get("query_params") or {}, variables))
        body = _subst_vars(step.get("body"), variables)

        cred_id = str(step.get("credential_id") or run_doc.get("credential_id") or "").strip()
        if step.get("requires_auth") and cred_id:
            auth = self.credentials.resolve(cred_id)
            if auth is not None:
                secrets.append(auth.secret)
                raw_url, headers = apply_auth(raw_url, headers, auth)
        if step.get("requires_auth") and "Authorization" not in headers and variables.get("access_token"):
            tok = str(variables["access_token"])
            secrets.append(tok)
            headers["Authorization"] = f"Bearer {tok}"

        t0 = time.monotonic()
        try:
            resp = client.request(
                step["method"],
                raw_url,
                headers=headers,
                params=params,
                json=body if body is not None and step["method"] in _WRITE_METHODS else None,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            try:
                body_json = resp.json()
            except ValueError:
                body_json = None
            failures = _eval_assertions(
                step.get("assertions") or (),
                status_code=resp.status_code,
                body_json=body_json,
                latency_ms=latency_ms,
            )
            extracted: dict[str, Any] = {}
            if not failures and body_json is not None:
                for var_name, expr in (step.get("extract") or {}).items():
                    val = _extract_json_path(body_json, str(expr))
                    if val is not None:
                        variables[str(var_name)] = val
                        extracted[str(var_name)] = val
            step["status"] = "failed" if failures else "passed"
            step["status_code"] = resp.status_code
            step["latency_ms"] = latency_ms
            step["response_excerpt"] = _redact(resp.text[:1000], secrets)
            step["failures"] = failures
            step["extracted"] = extracted
            writer.emit(
                EventType.STEP_FINISHED,
                {
                    "step_id": step_id,
                    "status": "ok" if not failures else "failed",
                    "artifact_refs": [],
                    "observations": {"status_code": resp.status_code, "latency_ms": latency_ms},
                },
                run_id=run_id,
                step_id=step_id,
            )
        except httpx.HTTPError as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            err = _redact(f"{type(exc).__name__}: {exc}", secrets)
            step["status"] = "failed"
            step["latency_ms"] = latency_ms
            step["failures"] = [err]
            writer.emit(
                EventType.STEP_FINISHED,
                {"step_id": step_id, "status": "failed", "artifact_refs": [], "error_message": err},
                run_id=run_id,
                step_id=step_id,
            )

    def _finish_run(self, run_doc: dict[str, Any], writer: Writer, *, status: str, reason: str) -> dict[str, Any]:
        run_id = str(run_doc["run_id"])
        steps = run_doc["steps"]
        passed_cnt = sum(1 for s in steps if s["status"] == "passed")
        run_doc["status"] = status
        run_doc["cursor"] = len(steps)
        run_doc["finished_at"] = _utc_now()
        writer.emit(
            EventType.SUMMARY_RENDERED,
            {
                "conclusion": f"API 验真结束：{passed_cnt}/{len(steps)} 步通过（{status}）",
                "generated_by": "api_studio_runner",
                "sourced_count": len(steps),
                "inferred_count": 0,
            },
            run_id=run_id,
        )
        if status == "completed":
            writer.emit(
                EventType.RUN_COMPLETED,
                {"result": {"run_id": run_id, "verdict": "completed", "passed": passed_cnt, "total": len(steps)}},
                run_id=run_id,
            )
        else:
            writer.emit(EventType.RUN_FAILED, {"reason": reason or "api_studio_failed"}, run_id=run_id)
        run_doc["audit_digest"] = replay_digest(self.store.read(run_id=run_id))
        return self.projects.save_run(run_doc)


def diagnose_run(run_doc: Mapping[str, Any], model: ModelPort | None) -> str:
    """使用当前 BYO-LLM 对失败步骤进行根因定位与修复建议。"""
    failed = [s for s in (run_doc.get("steps") or ()) if s.get("status") == "failed"]
    if not failed:
        return "本次运行全部步骤均已通过，无需诊断。"
    brief = json.dumps(
        [
            {
                "step": s["step_id"],
                "name": s["name"],
                "method": s["method"],
                "path": s["path"],
                "status_code": s.get("status_code"),
                "failures": s.get("failures"),
                "response_excerpt": str(s.get("response_excerpt") or "")[:400],
            }
            for s in failed[:5]
        ],
        ensure_ascii=False,
    )
    if model is not None:
        try:
            reply = model.complete(
                system="你是资深后端与 API 测试专家。根据失败证据直接给出：1) 根因定位 2) 修复建议。",
                prompt=f"目标地址：{run_doc.get('base_url')}\n失败步骤详情：\n{brief}",
                temperature=0.1,
                thinking="disabled",
            )
            text = (reply.text or "").strip()
            if text:
                return text[:2000]
        except (ModelUnavailable, RuntimeError, ValueError):
            pass
    lines = ["基于确定性证据的失败摘要："]
    for s in failed:
        lines.append(f"- {s['step_id']} `{s['method']} {s['path']}` → {'; '.join(s.get('failures') or ['未知失败'])}")
    return "\n".join(lines)


def render_verification_report(project: Mapping[str, Any], run_doc: Mapping[str, Any]) -> str:
    """生成带审计摘要的 Markdown《发版验真报告》。"""
    steps = list(run_doc.get("steps") or ())
    passed = sum(1 for s in steps if s.get("status") == "passed")
    lines = [
        f"# API 发版验真报告 · {project.get('name') or project.get('title')}",
        "",
        f"- **Run ID**：`{run_doc.get('run_id')}`",
        f"- **目标环境**：`{run_doc.get('base_url')}`",
        f"- **最终结论**：`{run_doc.get('status')}`（通过 {passed}/{len(steps)} 步）",
        f"- **审计哈希链指纹**：`{run_doc.get('audit_digest') or '-'}`",
        f"- **开始/结束时间**：{run_doc.get('started_at')} ~ {run_doc.get('finished_at') or '-'}",
        "",
        "## 执行明细",
        "",
        "| 步骤 | 用例 | 方法与路径 | 状态码 | 耗时 | 结论 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for s in steps:
        fail_txt = "; ".join(s.get("failures") or ())
        verdict = "通过" if s.get("status") == "passed" else f"失败: {fail_txt}"
        lines.append(
            f"| {s.get('step_id')} | {s.get('name')} | `{s.get('method')} {s.get('path')}` | "
            f"{s.get('status_code') or '-'} | {s.get('latency_ms', 0)}ms | {verdict} |"
        )
    if run_doc.get("diagnosis"):
        lines.extend(["", "## AI 根因诊断", "", str(run_doc["diagnosis"])])
    return "\n".join(lines) + "\n"
