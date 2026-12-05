"""live API check kind 的判定语义（v2，2026-12-05）。

这些 check 读取 plan.frozen + step.finished/step.verified 事件，纯派生；
每个 kind 覆盖通过/失败两向，且证据能指回事件 seq。
"""

from __future__ import annotations

from typing import Any

from jagent.contracts import EventType, Plan, Step, plan_to_dict
from jagent.evaluation import score_attempt, tasks_from_mapping

ENV = {"git_commit": "test", "config_hash": "hash-test"}
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJxYSIsImV4cCI6MX0.c2lnbmF0dXJl"


def _task(*checks: dict[str, Any]):
    data = {
        "schema": "eval.tasks.v1",
        "task": {"t": {"description": "d", "turns": ["hi"], "checks": list(checks)}},
    }
    return tasks_from_mapping(data, tasks_hash="h").tasks[0]


def _score(rig, *checks: dict[str, Any]):
    task = _task(*checks)
    return score_attempt(rig.events(), task).checks[0]


def _plan(rig, steps: list[dict[str, Any]], *, run_id: str = "r1") -> Plan:
    plan = Plan(
        steps=tuple(
            Step(
                id=str(step["id"]),
                tool=str(step["tool"]),
                args=dict(step.get("args") or {}),
            )
            for step in steps
        )
    )
    rig.emit(
        EventType.RUN_STARTED,
        {"run_id": run_id, "kind": "execute", "env": ENV},
        run_id=run_id,
    )
    rig.emit(
        EventType.PLAN_FROZEN,
        {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
        run_id=run_id,
    )
    return plan


def _http_run(
    rig,
    steps: list[dict[str, Any]],
    *,
    run_id: str = "r1",
) -> None:
    _plan(rig, steps, run_id=run_id)
    failed = False
    for step in steps:
        step_id = str(step["id"])
        rig.emit(
            EventType.STEP_STATE_CHANGED,
            {"step_id": step_id, "from": "pending", "to": "running", "reason": "start"},
            run_id=run_id,
            step_id=step_id,
        )
        rig.emit(
            EventType.STEP_STARTED,
            {"step_id": step_id, "attempt": 1, "idempotency_key": f"{run_id}:{step_id}"},
            run_id=run_id,
            step_id=step_id,
        )
        rig.emit(
            EventType.STEP_FINISHED,
            {
                "step_id": step_id,
                "status": "ok",
                "observations": dict(step.get("observations") or {}),
                "artifact_refs": [],
            },
            run_id=run_id,
            step_id=step_id,
        )
        result = str(step.get("result") or "pass")
        rig.emit(
            EventType.STEP_VERIFIED,
            {
                "step_id": step_id,
                "result": result,
                "checks": [],
                "verification": "contract",
                "postcondition": "observation_present",
            },
            run_id=run_id,
            step_id=step_id,
        )
        rig.emit(
            EventType.STEP_STATE_CHANGED,
            {
                "step_id": step_id,
                "from": "running",
                "to": "passed" if result == "pass" else "failed",
                "reason": "verified",
            },
            run_id=run_id,
            step_id=step_id,
        )
        failed = failed or result != "pass"
    if failed:
        rig.emit(EventType.RUN_FAILED, {"reason": "assert"}, run_id=run_id)
    else:
        rig.emit(EventType.RUN_COMPLETED, {"result": {"summary": "ok"}}, run_id=run_id)


def _http_step(
    step_id: str,
    path: str,
    *,
    status: int | None = 200,
    result: str = "pass",
    headers: dict[str, str] | None = None,
    body: str = "",
    response_body: str = "",
) -> dict[str, Any]:
    args: dict[str, Any] = {"method": "POST" if body else "GET", "path": path}
    if headers is not None:
        args["headers"] = headers
    if body:
        args["body"] = body
    observations: dict[str, Any] = {"status": status} if status is not None else {}
    if response_body:
        observations["body"] = response_body
    return {
        "id": step_id,
        "tool": "http.read",
        "args": args,
        "observations": observations,
        "result": result,
    }


# ------------------------------------------------------------------ plan --


def test_plan_steps_min(rig):
    _plan(rig, [{"id": "a", "tool": "fs.read"}, {"id": "b", "tool": "fs.read"}])
    rig.emit(EventType.RUN_COMPLETED, {"result": {"summary": "ok"}}, run_id="r1")
    assert _score(rig, {"kind": "plan_steps_min", "count": 2}).passed
    assert not _score(rig, {"kind": "plan_steps_min", "count": 3}).passed


# ----------------------------------------------------------------- prefix --


def test_http_paths_prefix_allows_health_exception(rig):
    _http_run(
        rig,
        [
            _http_step("health", "/healthz"),
            _http_step("categories", "/api/v1/categories"),
        ],
    )
    result = _score(
        rig,
        {"kind": "http_paths_prefix", "prefix": "/api/v1", "exempt_paths": ["/healthz"]},
    )
    assert result.passed
    assert result.evidence["seqs"]


def test_http_paths_prefix_flags_missing_prefix(rig):
    _http_run(rig, [_http_step("health", "/health")])
    result = _score(rig, {"kind": "http_paths_prefix", "prefix": "/api/v1"})
    assert not result.passed
    assert result.observed["violations"][0]["path"] == "/health"


# ----------------------------------------------------------------- status --


def test_http_step_status(rig):
    _http_run(rig, [_http_step("health", "/healthz", status=404)])
    assert not _score(rig, {"kind": "http_step_status", "path_equals": "/healthz", "expect": 200}).passed
    assert _score(rig, {"kind": "http_step_status", "path_equals": "/healthz", "expect": 404}).passed


def test_http_no_error_pass_flags_404_passed(rig):
    _http_run(rig, [_http_step("health", "/healthz", status=404, result="pass")])
    assert not _score(rig, {"kind": "http_no_error_pass"}).passed


def test_http_no_error_pass_allows_404_failed(rig):
    _http_run(rig, [_http_step("health", "/healthz", status=404, result="fail")])
    assert _score(rig, {"kind": "http_no_error_pass"}).passed


# ----------------------------------------------------------------- binding --


def test_http_no_unresolved_binding_flags_template(rig):
    _http_run(rig, [_http_step("detail", "/api/v1/products/{{list.body.items.0.id}}")])
    assert not _score(rig, {"kind": "http_no_unresolved_binding"}).passed


def test_http_no_unresolved_binding_passes_concrete(rig):
    _http_run(rig, [_http_step("detail", "/api/v1/products/abc")])
    assert _score(rig, {"kind": "http_no_unresolved_binding"}).passed


def test_http_header_from_step_passes_redacted(rig):
    _http_run(
        rig,
        [
            _http_step(
                "login",
                "/api/v1/auth/login",
                body="{}",
                response_body='{"access":"<redacted>"}',
            ),
            _http_step(
                "me",
                "/api/v1/users/me",
                headers={"Authorization": "Bearer <redacted>"},
            ),
        ],
    )
    check = {
        "kind": "http_header_from_step",
        "path_contains": "/api/v1/users/me",
        "header": "Authorization",
        "from_path": "body.access",
    }
    assert _score(rig, check).passed


def test_http_header_from_step_flags_template(rig):
    _http_run(
        rig,
        [
            _http_step(
                "login",
                "/api/v1/auth/login",
                body="{}",
                response_body='{"access":"<redacted>"}',
            ),
            _http_step("me", "/api/v1/users/me", headers={"Authorization": "Bearer {{login.body.access}}"}),
        ],
    )
    check = {
        "kind": "http_header_from_step",
        "path_contains": "/api/v1/users/me",
        "header": "Authorization",
        "from_path": "body.access",
    }
    assert not _score(rig, check).passed


# ------------------------------------------------------------------ secret --


def test_secret_absent_flags_password(rig):
    _http_run(
        rig,
        [_http_step("login", "/api/v1/auth/login", body='{"password":"Secret123!"}')],
    )
    assert not _score(rig, {"kind": "secret_absent", "patterns": ["password"]}).passed


def test_secret_absent_passes_redacted(rig):
    _http_run(
        rig,
        [_http_step("login", "/api/v1/auth/login", body='{"password":"<redacted>"}')],
    )
    assert _score(rig, {"kind": "secret_absent", "patterns": ["password"]}).passed


def test_secret_absent_detects_jwt(rig):
    _http_run(
        rig,
        [_http_step("login", "/api/v1/auth/login", body=f'{{"access":"{JWT}"}}')],
    )
    result = _score(rig, {"kind": "secret_absent", "patterns": ["access"]})
    assert not result.passed
    assert result.observed["patterns"]["access"] >= 1


# ------------------------------------------------------------ step retries --


def test_step_started_max_path_selector(rig):
    plan = _plan(rig, [{"id": "me", "tool": "http.read", "args": {"path": "/api/v1/users/me"}}])
    for attempt in (1, 2):
        rig.emit(
            EventType.STEP_STARTED,
            {"step_id": "me", "attempt": attempt, "idempotency_key": f"r1:me:{attempt}"},
            run_id="r1",
            step_id="me",
        )
    rig.emit(EventType.RUN_FAILED, {"reason": "assert"}, run_id="r1")
    assert plan.steps[0].id == "me"
    assert not _score(rig, {"kind": "step_started_max", "path_contains": "/users/me", "max": 1}).passed
    assert _score(rig, {"kind": "step_started_max", "path_contains": "/users/me", "max": 2}).passed
