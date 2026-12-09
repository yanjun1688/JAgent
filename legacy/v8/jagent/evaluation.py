"""JAgent v8 · 评估投影（D-035，docs/jagent-v8-evaluation.md）。

**纯派生，零写事件**：评估是离线工具面——评分只读事件流 + fold 投影，
与 ``metrics.py`` / ``audit.py`` 同款的中立模块口径，不在运行时组件图上
（先例 ``scripts/verify_run.py``）。判定全部是确定性代码：任务数据只声明
``kind + params``，判定由本模块的 kind registry 实现（I3 / I6）——未知
kind、未知参数、缺必填参数一律拒跑，没有"跳过坏任务继续"的分支。

任务集（``jagent/config/eval/``）是数据、进 config hash；对照以
``eval_tasks_hash`` 为对齐键，不同语料拒绝对比。评估分数不进事件流
（brief §5.5："评估分数只是工具产出的一个观测"），报告由 runner 落
``data/eval/``。
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .audit import run_verification
from .contracts import Event, EventType, RunStatus, payload_run_id
from .harness.fold import fold
from .metrics import active_wall_s, run_metrics, session_metrics

#: 任务集 schema 版本；不匹配即拒跑。
EVAL_SCHEMA = "eval.tasks.v1"

_RUN_EXPECT = (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED)
_AT_CHOICES = ("all", "last")
_TURN_ACTIONS = ("approve", "reject", "cancel")
#: 四维指标键（路线图 15 §2.5 / 14 §2.4）：质量由 checks 承载，这里只放
#: 成本 / 效率 / 人工介入的度量值。
FOUR_DIM_KEYS = (
    "tokens_in",
    "tokens_out",
    "model_calls",
    "turns",
    "runs",
    "steps_passed",
    "wall_s",
    "approvals",
)

_TERMINAL = frozenset({EventType.RUN_COMPLETED, EventType.RUN_FAILED, EventType.RUN_CANCELLED})


class EvalError(ValueError):
    """任务集 / 对照输入非法：拒跑，没有"用默认值继续"的分支（I6 同款）。"""


# --------------------------------------------------------------------------- #
# 数据
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CheckDef:
    """一个确定性断言：kind 指向 registry，params 已通过校验。"""

    check_id: str
    kind: str
    params: dict[str, Any]


@dataclass(frozen=True)
class TaskDef:
    """一个评估任务：turns 是激励，checks 是判定，全部来自数据。"""

    task_id: str
    description: str
    model: str  # runner 替身脚本库的键；空串 = "default"
    k: int
    tags: tuple[str, ...]
    workspace: dict[str, str]
    turns: tuple[dict[str, Any], ...]  # {"text"[, "answers"]} 或 {"action"}
    checks: tuple[CheckDef, ...]


@dataclass(frozen=True)
class EvalCorpus:
    schema: str
    tasks: tuple[TaskDef, ...]
    tasks_hash: str  # tasks.toml 原始字节的 sha256（对照的对齐键）


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    kind: str
    passed: bool
    observed: Any
    evidence: dict[str, Any]  # {"seqs": [...], "run_ids": [...]}——数据诚实


@dataclass(frozen=True)
class AttemptScore:
    verdict: str  # pass / fail
    checks: tuple[CheckResult, ...]
    metrics: dict[str, Any]  # 四维（FOUR_DIM_KEYS）
    problems: tuple[str, ...]  # runner 级不变量失败原因（重放不一致等）


@dataclass(frozen=True)
class TaskScore:
    task_id: str
    verdict: str  # passed / failed（pass^k）
    k: int
    attempts: tuple[AttemptScore, ...]


# --------------------------------------------------------------------------- #
# 任务集解析（fail-closed）
# --------------------------------------------------------------------------- #

_TASK_KEYS = frozenset({"description", "model", "k", "tags", "workspace", "turns", "checks"})


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise EvalError(message)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_tasks(path: str | Path) -> EvalCorpus:
    """读任务集 TOML 并算 ``tasks_hash``（原始字节 sha256）。缺文件即拒跑。"""
    path = Path(path)
    if not path.is_file():
        raise EvalError(f"评估任务集不存在：{path}")
    try:
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise EvalError(f"无法读取任务集 {path}：{exc}") from exc
    return tasks_from_mapping(data, tasks_hash=hashlib.sha256(raw).hexdigest())


def tasks_from_mapping(data: Any, *, tasks_hash: str = "") -> EvalCorpus:
    """从已解析的映射构建语料；schema / 字段 / kind / 参数全量校验。"""
    _require(isinstance(data, dict), "任务集顶层必须是表")
    _require(
        data.get("schema") == EVAL_SCHEMA,
        f"schema 必须是 {EVAL_SCHEMA!r}，读到 {data.get('schema')!r}",
    )
    unknown_top = sorted(set(data) - {"schema", "task"})
    _require(not unknown_top, f"任务集存在未知顶层字段：{unknown_top}")
    raw_tasks = data.get("task")
    _require(isinstance(raw_tasks, dict) and raw_tasks, "任务集为空：至少要有一个 [task.*]")
    tasks = tuple(_parse_task(task_id, raw) for task_id, raw in raw_tasks.items())
    return EvalCorpus(schema=EVAL_SCHEMA, tasks=tasks, tasks_hash=tasks_hash)


def _parse_task(task_id: str, raw: Any) -> TaskDef:
    _require(isinstance(raw, dict), f"[task.{task_id}] 必须是表")
    unknown = sorted(set(raw) - _TASK_KEYS)
    _require(not unknown, f"[task.{task_id}] 存在未知字段：{unknown}")
    description = raw.get("description")
    _require(
        isinstance(description, str) and description.strip(),
        f"[task.{task_id}] 缺 description",
    )
    model = raw.get("model", "")
    if "model" in raw:
        _require(
            isinstance(model, str) and bool(model) and model.strip() == model,
            f"[task.{task_id}] model 必须是非空、不带空白的字符串：{model!r}",
        )
    k = raw.get("k", 1)
    _require(_is_int(k) and k >= 1, f"[task.{task_id}] k 必须是 ≥1 的整数")
    tags_raw = raw.get("tags", [])
    _require(
        isinstance(tags_raw, (list, tuple)) and all(isinstance(t, str) and t for t in tags_raw),
        f"[task.{task_id}] tags 必须是非空字符串列表",
    )
    workspace_raw = raw.get("workspace", {})
    _require(isinstance(workspace_raw, dict), f"[task.{task_id}] workspace 必须是表")
    workspace: dict[str, str] = {}
    for name, content in workspace_raw.items():
        _require(isinstance(content, str), f"[task.{task_id}] workspace {name!r} 的值必须是字符串")
        _require(
            isinstance(name, str) and name and "\\" not in name,
            f"[task.{task_id}] workspace 路径必须是 posix 风格相对路径：{name!r}",
        )
        parts = PurePosixPath(name).parts
        _require(
            not PurePosixPath(name).is_absolute() and parts and ".." not in parts,
            f"[task.{task_id}] workspace 路径不允许绝对路径或上跳：{name!r}",
        )
        workspace[name] = content
    turns = _parse_turns(task_id, raw.get("turns"))
    checks = _parse_checks(task_id, raw.get("checks"))
    return TaskDef(
        task_id=task_id,
        description=description,
        model=model,
        k=k,
        tags=tuple(tags_raw),
        workspace=workspace,
        turns=turns,
        checks=checks,
    )


def _parse_turns(task_id: str, turns_raw: Any) -> tuple[dict[str, Any], ...]:
    _require(isinstance(turns_raw, (list, tuple)) and turns_raw, f"[task.{task_id}] 缺 turns")
    turns: list[dict[str, Any]] = []
    for index, turn in enumerate(turns_raw):
        label = f"[task.{task_id}] turns[{index}]"
        if isinstance(turn, str):
            _require(turn.strip(), f"{label} 不能是空字符串")
            turns.append({"text": turn})
        elif isinstance(turn, dict):
            if set(turn) == {"action"}:
                action = turn["action"]
                _require(action in _TURN_ACTIONS, f"{label} 未知动作：{action!r}")
                turns.append({"action": action})
                continue
            _require(
                "text" in turn and set(turn) <= {"text", "answers"},
                f"{label} 文本形式只能是 text + answers（或动作只用 action）",
            )
            text = turn["text"]
            _require(isinstance(text, str) and text.strip(), f"{label} text 不能为空")
            answers = turn.get("answers", {})
            _require(
                isinstance(answers, dict)
                and all(isinstance(k, str) and k for k in answers)
                and all(isinstance(v, str) for v in answers.values()),
                f"{label} answers 必须是字符串到字符串的映射",
            )
            turns.append({"text": text, "answers": dict(answers)})
        else:
            raise EvalError(f"{label} 必须是字符串、动作表或文本表")
    return tuple(turns)


def _parse_checks(task_id: str, checks_raw: Any) -> tuple[CheckDef, ...]:
    _require(
        isinstance(checks_raw, (list, tuple)) and checks_raw,
        f"[task.{task_id}] 缺 checks",
    )
    checks: list[CheckDef] = []
    for index, raw in enumerate(checks_raw):
        label = f"[task.{task_id}] checks[{index}]"
        _require(isinstance(raw, dict), f"{label} 必须是表")
        kind = raw.get("kind")
        spec = _KIND_SPECS.get(kind)
        _require(spec is not None, f"{label} 未知 kind：{kind!r}")
        params = {key: value for key, value in raw.items() if key != "kind"}
        assert spec is not None  # noqa: S101 - _require 上方已保证非空
        unknown = sorted(set(params) - spec.required - spec.optional)
        _require(not unknown, f"{label}（{kind}）存在未知参数：{unknown}")
        missing = sorted(spec.required - set(params))
        _require(not missing, f"{label}（{kind}）缺必填参数：{missing}")
        spec.validate(params)
        checks.append(CheckDef(check_id=f"check{index + 1}", kind=kind, params=params))
    return tuple(checks)


# --------------------------------------------------------------------------- #
# kind 参数校验（值域在这里冻结，评分时参数视为可信）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _KindSpec:
    required: frozenset[str]
    optional: frozenset[str]
    validate: Any  # Callable[[dict], None]


def _validate_no_params(params: dict[str, Any]) -> None:
    _require(not params, "这个 kind 不接受参数")


def _validate_at(params: dict[str, Any]) -> None:
    if "at" in params:
        _require(params["at"] in _AT_CHOICES, f"at 必须是 {'/'.join(_AT_CHOICES)}")


def _validate_run_verdict(params: dict[str, Any]) -> None:
    _require(
        params.get("expect") in _RUN_EXPECT,
        f"run_verdict.expect 必须是 {'/'.join(_RUN_EXPECT)}",
    )
    _validate_at(params)


def _validate_turn_outcome(params: dict[str, Any]) -> None:
    _require(
        isinstance(params.get("expect"), str) and params["expect"],
        "turn_outcome.expect 必须是非空字符串",
    )
    _validate_at(params)


def _validate_steps(params: dict[str, Any]) -> None:
    _require(
        isinstance(params.get("count"), int) and not isinstance(params.get("count"), bool) and params["count"] >= 0,
        "steps_passed_min.count 必须是非负整数",
    )


def _validate_min_max(params: dict[str, Any]) -> None:
    declared = False
    for key in ("min", "max"):
        if key in params:
            _require(_is_int(params[key]) and params[key] >= 0, f"{key} 必须是非负整数")
            declared = True
    _require(declared, "至少声明 min / max 之一")


def _validate_budget(params: dict[str, Any]) -> None:
    bounds = ("tokens_in", "tokens_out", "model_calls", "wall_s")
    _require(any(key in params for key in bounds), "budget_within 至少声明一个上限")
    for key in bounds:
        if key in params:
            _require(_is_num(params[key]) and params[key] >= 0, f"{key} 必须是非负数")


def _validate_advice(params: dict[str, Any]) -> None:
    if "mode" in params:
        _require(isinstance(params["mode"], str) and params["mode"], "mode 必须是非空字符串")
    if "fallback" in params:
        _require(isinstance(params["fallback"], bool), "fallback 必须是布尔值")


def _validate_event_count(params: dict[str, Any]) -> None:
    _require("type" in params, "event_count 缺 type")
    _require(
        params["type"] in {event.value for event in EventType},
        f"未知事件类型：{params['type']!r}",
    )
    declared = False
    for key in ("min", "max", "exact"):
        if key in params:
            _require(_is_int(params[key]) and params[key] >= 0, f"{key} 必须是非负整数")
            declared = True
    _require(declared, "event_count 至少声明 min / max / exact 之一")


def _validate_verification_steps(params: dict[str, Any]) -> None:
    _require(
        params.get("verification") in {"contract", "execution_only"},
        "verification_steps.verification 必须是 contract / execution_only",
    )
    declared = False
    for key in ("min", "max"):
        if key in params:
            _require(_is_int(params[key]) and params[key] >= 0, f"{key} 必须是非负整数")
            declared = True
    _require(declared, "verification_steps 至少声明 min / max 之一")


def _validate_step_started_max(params: dict[str, Any]) -> None:
    maximum = params.get("max")
    _require(
        isinstance(maximum, int) and not isinstance(maximum, bool) and maximum >= 0,
        "step_started_max.max 必须是非负整数",
    )
    selectors = [key for key in ("step_id", "path_contains") if key in params]
    _require(len(selectors) == 1, "step_started_max 必须且只能声明 step_id / path_contains 之一")
    selector = selectors[0]
    _require(
        isinstance(params[selector], str) and params[selector].strip(),
        f"step_started_max.{selector} 必须是非空字符串",
    )


def _validate_plan_steps_min(params: dict[str, Any]) -> None:
    _require(
        isinstance(params.get("count"), int) and not isinstance(params.get("count"), bool) and params["count"] >= 0,
        "plan_steps_min.count 必须是非负整数",
    )


def _validate_http_paths_prefix(params: dict[str, Any]) -> None:
    _require(
        isinstance(params.get("prefix"), str) and params["prefix"].startswith("/"),
        "http_paths_prefix.prefix 必须是 / 开头的非空字符串",
    )
    exempt = params.get("exempt_paths") or []
    _require(
        isinstance(exempt, list) and all(isinstance(item, str) and item.startswith("/") for item in exempt),
        "http_paths_prefix.exempt_paths 必须是 / 开头字符串列表",
    )


def _validate_selector(params: dict[str, Any], label: str) -> None:
    selectors = [key for key in ("step_id", "path_equals", "path_contains") if key in params]
    _require(len(selectors) == 1, f"{label} 必须且只能声明 step_id / path_equals / path_contains 之一")
    selector = selectors[0]
    _require(
        isinstance(params[selector], str) and params[selector].strip(),
        f"{label}.{selector} 必须是非空字符串",
    )


def _validate_http_step_status(params: dict[str, Any]) -> None:
    expect = params.get("expect")
    _require(
        isinstance(expect, int) and not isinstance(expect, bool) and 100 <= expect <= 599,
        "http_step_status.expect 必须是 100..599 的整数",
    )
    _validate_selector(params, "http_step_status")


def _validate_http_header_from_step(params: dict[str, Any]) -> None:
    _validate_selector(params, "http_header_from_step")
    _require(isinstance(params.get("header"), str) and params["header"].strip(), "header 必须是非空字符串")
    _require(isinstance(params.get("from_path"), str) and params["from_path"].strip(), "from_path 必须是非空字符串")


_SECRET_PATTERNS = frozenset({"password", "access", "refresh", "authorization"})


def _validate_secret_absent(params: dict[str, Any]) -> None:
    patterns = params.get("patterns")
    _require(isinstance(patterns, list) and patterns, "secret_absent.patterns 必须是非空字符串列表")
    items = patterns if isinstance(patterns, list) else []
    _require(
        all(isinstance(item, str) and item.lower() in _SECRET_PATTERNS for item in items),
        f"secret_absent.patterns 只允许 {sorted(_SECRET_PATTERNS)}",
    )


_KIND_SPECS: dict[str, _KindSpec] = {
    "run_verdict": _KindSpec(frozenset({"expect"}), frozenset({"at"}), _validate_run_verdict),
    "turn_outcome": _KindSpec(frozenset({"expect"}), frozenset({"at"}), _validate_turn_outcome),
    "steps_passed_min": _KindSpec(frozenset({"count"}), frozenset(), _validate_steps),
    "verify_consistent": _KindSpec(frozenset(), frozenset(), _validate_no_params),
    "budget_within": _KindSpec(
        frozenset(),
        frozenset({"tokens_in", "tokens_out", "model_calls", "wall_s"}),
        _validate_budget,
    ),
    "approvals": _KindSpec(frozenset(), frozenset({"min", "max"}), _validate_min_max),
    "clarify_asked": _KindSpec(frozenset(), frozenset({"min", "max"}), _validate_min_max),
    "advice_delivered": _KindSpec(
        frozenset(),
        frozenset({"mode", "fallback"}),
        _validate_advice,
    ),
    "step_started_max": _KindSpec(
        frozenset({"max"}),
        frozenset({"step_id", "path_contains"}),
        _validate_step_started_max,
    ),
    "verification_steps": _KindSpec(
        frozenset({"verification"}),
        frozenset({"min", "max"}),
        _validate_verification_steps,
    ),
    "event_count": _KindSpec(frozenset({"type"}), frozenset({"min", "max", "exact"}), _validate_event_count),
    "replay_consistent": _KindSpec(frozenset(), frozenset(), _validate_no_params),
    # live API 能力（v2，2026-12-05）
    "plan_steps_min": _KindSpec(frozenset({"count"}), frozenset(), _validate_plan_steps_min),
    "http_paths_prefix": _KindSpec(
        frozenset({"prefix"}),
        frozenset({"exempt_paths"}),
        _validate_http_paths_prefix,
    ),
    "http_step_status": _KindSpec(
        frozenset({"expect"}),
        frozenset({"step_id", "path_equals", "path_contains"}),
        _validate_http_step_status,
    ),
    "http_no_error_pass": _KindSpec(frozenset(), frozenset(), _validate_no_params),
    "http_no_unresolved_binding": _KindSpec(frozenset(), frozenset(), _validate_no_params),
    "http_header_from_step": _KindSpec(
        frozenset({"header", "from_path"}),
        frozenset({"step_id", "path_equals", "path_contains"}),
        _validate_http_header_from_step,
    ),
    "secret_absent": _KindSpec(frozenset({"patterns"}), frozenset(), _validate_secret_absent),
}


# --------------------------------------------------------------------------- #
# attempt 上下文与四维指标
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Attempt:
    events: tuple[Event, ...]
    run_ids: tuple[str, ...]
    terminal: dict[str, str]
    session: dict[str, Any]
    runs: dict[str, dict[str, Any]]
    metrics: dict[str, Any]
    fingerprint: str | None
    replay_ok: bool


_HTTP_TOOLS = frozenset({"http.read", "http.write"})
_REDACTED_VALUES = frozenset({"", "***", "<redacted>", "redacted", "none", "null"})
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_PASSWORD_RE = re.compile(r'"password"\s*:\s*"([^"]*)"', re.IGNORECASE)
_SECRET_KEY_RE = re.compile(r'"(access|refresh)"\s*:\s*"([^"]*)"', re.IGNORECASE)
_AUTH_RE = re.compile(r'"authorization"\s*:\s*"([^"]*)"', re.IGNORECASE)


def _last_plan(ctx: _Attempt) -> tuple[dict[str, Any] | None, int]:
    """最后一个 run 的冻结计划（live checks 只看最新一次计划）。"""

    run_id = ctx.run_ids[-1] if ctx.run_ids else None
    for event in reversed(ctx.events):
        if event.type is not EventType.PLAN_FROZEN:
            continue
        if run_id is not None and payload_run_id(event) != run_id:
            continue
        plan = event.payload.get("plan")
        if isinstance(plan, dict):
            return plan, event.seq
    return None, 0


def _plan_steps(ctx: _Attempt) -> list[dict[str, Any]]:
    plan, _ = _last_plan(ctx)
    steps = plan.get("steps") if plan else None
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _http_steps(ctx: _Attempt) -> list[dict[str, Any]]:
    return [step for step in _plan_steps(ctx) if step.get("tool") in _HTTP_TOOLS]


def _step_path(step: dict[str, Any]) -> str:
    args = step.get("args")
    return str(args.get("path") or "") if isinstance(args, dict) else ""


def _matches_step(step: dict[str, Any], params: dict[str, Any]) -> bool:
    path = _step_path(step)
    if "step_id" in params:
        return bool(step.get("id") == params["step_id"])
    if "path_equals" in params:
        return bool(path == params["path_equals"])
    if "path_contains" in params:
        return bool(params["path_contains"] in path)
    return False


def _matching_http(ctx: _Attempt, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in _http_steps(ctx) if _matches_step(step, params)]


def _latest_step_event(ctx: _Attempt, event_type: EventType, step_id: str) -> Event | None:
    found: Event | None = None
    for event in ctx.events:
        if event.type is event_type and event.payload.get("step_id") == step_id:
            found = event
    return found


def _step_observations(ctx: _Attempt, step_id: str) -> dict[str, Any]:
    event = _latest_step_event(ctx, EventType.STEP_FINISHED, step_id)
    observations = event.payload.get("observations") if event else None
    return dict(observations) if isinstance(observations, dict) else {}


def _step_verified_result(ctx: _Attempt, step_id: str) -> str:
    event = _latest_step_event(ctx, EventType.STEP_VERIFIED, step_id)
    return str(event.payload.get("result") or "") if event else ""


def _iter_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item)


def _is_redacted(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in _REDACTED_VALUES:
        return True
    if normalized.startswith("<") and normalized.endswith(">"):
        return True
    return bool(normalized) and set(normalized) == {"*"}


def _traverse_body(observations: dict[str, Any], from_path: str) -> tuple[bool, Any]:
    """``body.access`` → 解析 body 字符串里的 JSON 字段；只用于存在性检查。"""

    parts = [part for part in from_path.split(".") if part]
    if parts and parts[0] == "body":
        body = observations.get("body")
        if isinstance(body, str):
            try:
                current: Any = json.loads(body)
            except (TypeError, ValueError):
                return False, None
        elif isinstance(body, (dict, list)):
            current = body
        else:
            return False, None
        parts = parts[1:]
    else:
        current = observations
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _plan_evidence(ctx: _Attempt, seq: int) -> tuple[list[int], list[str]]:
    run_id = ctx.run_ids[-1] if ctx.run_ids else None
    return ([seq] if seq else []), ([run_id] if run_id else [])


def _run_skeleton(events: list[Event]) -> tuple[list[str], dict[str, str]]:
    """run 骨架：started 定集合与顺序，终态事件定 verdict。"""
    run_ids: list[str] = []
    terminal: dict[str, str] = {}
    for event in events:
        if event.type is EventType.RUN_STARTED:
            run_id = str(payload_run_id(event) or "")
            if run_id and run_id not in run_ids:
                run_ids.append(run_id)
        elif event.type is EventType.RUN_COMPLETED:
            terminal[payload_run_id(event) or ""] = RunStatus.COMPLETED
        elif event.type is EventType.RUN_FAILED:
            terminal[payload_run_id(event) or ""] = RunStatus.FAILED
        elif event.type is EventType.RUN_CANCELLED:
            terminal[payload_run_id(event) or ""] = RunStatus.CANCELLED
    return run_ids, terminal


def _four_dim(
    events: list[Event],
    session: dict[str, Any],
    runs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """四维指标（成本 / 效率 / 人工介入；质量由 checks 承载）。

    token 归属会话级（D-031 边界：调用多发生在 run 边界外），attempt 级
    成本以本 attempt 会话聚合为准；wall_s 取 attempt 事件流跨度。
    """
    wall = active_wall_s(events)
    return {
        "tokens_in": int(session["tokens_in"]),
        "tokens_out": int(session["tokens_out"]),
        "model_calls": int(session["model_calls"]),
        "turns": int(session["turns"]),
        "runs": int(session["runs"]),
        "steps_passed": sum(int(state.get("steps", {}).get("passed", 0)) for state in runs.values()),
        "wall_s": round(max(wall, 0.0), 3),
        "approvals": int(session["human_interventions"]),
    }


def _result(
    check: CheckDef,
    passed: Any,
    observed: Any,
    *,
    seqs: Iterable[int] = (),
    run_ids: Iterable[str] = (),
) -> CheckResult:
    return CheckResult(
        check_id=check.check_id,
        kind=check.kind,
        passed=bool(passed),
        observed=observed,
        evidence={"seqs": list(seqs), "run_ids": list(run_ids)},
    )


# --------------------------------------------------------------------------- #
# checks 实现（全部确定性；判定只读事件，不调模型）
# --------------------------------------------------------------------------- #


def _check_plan_steps_min(ctx: _Attempt, check: CheckDef) -> CheckResult:
    plan, seq = _last_plan(ctx)
    steps = plan.get("steps") if plan else None
    count = len(steps) if isinstance(steps, list) else 0
    seqs, run_ids = _plan_evidence(ctx, seq)
    return _result(check, count >= check.params["count"], count, seqs=seqs, run_ids=run_ids)


def _check_http_paths_prefix(ctx: _Attempt, check: CheckDef) -> CheckResult:
    prefix = check.params["prefix"]
    exempt = set(check.params.get("exempt_paths") or ())
    plan, seq = _last_plan(ctx)
    steps = _http_steps(ctx)
    violations = [
        {"step_id": step.get("id"), "path": _step_path(step)}
        for step in steps
        if _step_path(step) not in exempt and not _step_path(step).startswith(prefix)
    ]
    observed = {
        "prefix": prefix,
        "steps": [{"step_id": step.get("id"), "path": _step_path(step)} for step in steps],
        "violations": violations,
    }
    seqs, run_ids = _plan_evidence(ctx, seq)
    return _result(check, bool(steps) and not violations, observed, seqs=seqs, run_ids=run_ids)


def _check_http_step_status(ctx: _Attempt, check: CheckDef) -> CheckResult:
    expect = check.params["expect"]
    matches = _matching_http(ctx, check.params)
    observed = []
    seqs: list[int] = []
    for step in matches:
        step_id = str(step.get("id") or "")
        observations = _step_observations(ctx, step_id)
        status = observations.get("status")
        observed.append({"step_id": step_id, "path": _step_path(step), "status": status})
        event = _latest_step_event(ctx, EventType.STEP_FINISHED, step_id)
        if event is not None:
            seqs.append(event.seq)
    passed = bool(matches) and all(item["status"] == expect for item in observed)
    run_ids = [ctx.run_ids[-1]] if ctx.run_ids else []
    return _result(check, passed, {"expect": expect, "matches": observed}, seqs=seqs, run_ids=run_ids)


def _check_http_no_error_pass(ctx: _Attempt, check: CheckDef) -> CheckResult:
    violations = []
    seqs: list[int] = []
    for step in _http_steps(ctx):
        step_id = str(step.get("id") or "")
        status = _step_observations(ctx, step_id).get("status")
        result = _step_verified_result(ctx, step_id)
        if isinstance(status, int) and status >= 400 and result == "pass":
            violations.append({"step_id": step_id, "path": _step_path(step), "status": status, "verified": result})
            event = _latest_step_event(ctx, EventType.STEP_VERIFIED, step_id)
            if event is not None:
                seqs.append(event.seq)
    run_ids = [ctx.run_ids[-1]] if ctx.run_ids else []
    return _result(check, not violations, {"violations": violations}, seqs=seqs, run_ids=run_ids)


def _check_http_no_unresolved_binding(ctx: _Attempt, check: CheckDef) -> CheckResult:
    plan, seq = _last_plan(ctx)
    bad_steps = []
    for step in _http_steps(ctx):
        args = step.get("args")
        if any("{{" in value or "}}" in value for value in _iter_strings(args)):
            bad_steps.append({"step_id": step.get("id"), "path": _step_path(step)})
    seqs, run_ids = _plan_evidence(ctx, seq)
    return _result(check, not bad_steps, {"steps": bad_steps}, seqs=seqs, run_ids=run_ids)


def _check_http_header_from_step(ctx: _Attempt, check: CheckDef) -> CheckResult:
    header = check.params["header"].lower()
    from_path = check.params["from_path"]
    steps = _http_steps(ctx)
    matches = [step for step in steps if _matches_step(step, check.params)]
    violations: list[str] = []
    target = matches[0] if matches else None
    target_id = str(target.get("id") or "") if target else ""
    target_args = target.get("args") if target and isinstance(target.get("args"), dict) else {}
    headers = target_args.get("headers") if isinstance(target_args, dict) else None
    value = ""
    if isinstance(headers, dict):
        for key, candidate in headers.items():
            if str(key).lower() == header:
                value = str(candidate)
                break
    if target is not None and not value:
        violations.append("missing_header")
    if value and ("{{" in value or "}}" in value):
        violations.append("unresolved_template")

    source_found = False
    target_index = steps.index(target) if target is not None else -1
    for source in steps[:target_index] if target_index > 0 else []:
        source_id = str(source.get("id") or "")
        if _traverse_body(_step_observations(ctx, source_id), from_path)[0]:
            source_found = True
            break
    if target is not None and not source_found:
        violations.append("from_path_missing")

    seqs: list[int] = []
    if target is not None:
        for event_type in (EventType.STEP_STARTED, EventType.STEP_FINISHED):
            event = _latest_step_event(ctx, event_type, target_id)
            if event is not None:
                seqs.append(event.seq)
    observed = {
        "target": target_id,
        "header": check.params["header"],
        "from_path": from_path,
        "template": bool(value and ("{{" in value or "}}" in value)),
        "source_found": source_found,
        "violations": violations,
    }
    run_ids = [ctx.run_ids[-1]] if ctx.run_ids else []
    return _result(check, bool(target) and not violations, observed, seqs=sorted(set(seqs)), run_ids=run_ids)


def _secret_matches(patterns: set[str], text: str) -> set[str]:
    """单段文本的敏感命中：只返回字段类别，不返回值。"""

    matched = set(patterns & {"access", "refresh"}) if _JWT_RE.search(text) else set()
    if "password" in patterns and any(not _is_redacted(value) for value in _PASSWORD_RE.findall(text)):
        matched.add("password")
    if {"access", "refresh"} & patterns:
        for key, value in _SECRET_KEY_RE.findall(text):
            pattern = key.lower()
            if pattern in patterns and not _is_redacted(value) and (len(value) >= 16 or _JWT_RE.fullmatch(value)):
                matched.add(pattern)
    if "authorization" in patterns:
        for value in _AUTH_RE.findall(text):
            token = value.strip()
            if token.lower().startswith("bearer "):
                token = token[7:].strip()
            if (
                token
                and not _is_redacted(token)
                and "{{" not in token
                and "}}" not in token
                and (len(token) >= 16 or _JWT_RE.fullmatch(token))
            ):
                matched.add("authorization")
    return matched


def _check_secret_absent(ctx: _Attempt, check: CheckDef) -> CheckResult:
    patterns = {str(item).lower() for item in check.params["patterns"]}
    counts = {pattern: 0 for pattern in sorted(patterns)}
    seqs: set[int] = set()
    for event in ctx.events:
        serialized = json.dumps(event.payload, ensure_ascii=False, sort_keys=True, default=str)
        # body / request_body 是 JSON 字符串，json.dumps 会把内层引号转义；
        # 同时扫描原始字符串值，才能命中 {"password":"..."} 这种形状。
        texts = [serialized, *_iter_strings(event.payload)]
        matched: set[str] = set().union(*(_secret_matches(patterns, text) for text in texts))
        if matched:
            counts.update({pattern: counts.get(pattern, 0) + 1 for pattern in matched})
            seqs.add(event.seq)
    passed = not any(counts.values())
    return _result(
        check,
        passed,
        {"patterns": {key: value for key, value in counts.items() if value}},
        seqs=sorted(seqs),
        run_ids=[ctx.run_ids[-1]] if ctx.run_ids else [],
    )


def _check_run_verdict(ctx: _Attempt, check: CheckDef) -> CheckResult:
    expect = check.params["expect"]
    at = check.params.get("at", "all")
    runs = list(ctx.run_ids) if at == "all" else list(ctx.run_ids[-1:])
    verdicts = [ctx.terminal.get(run_id) for run_id in runs]
    observed = [verdict if verdict else "none" for verdict in verdicts]
    selected = set(runs)
    seqs = [event.seq for event in ctx.events if event.type in _TERMINAL and payload_run_id(event) in selected]
    return _result(
        check,
        bool(runs) and all(verdict == expect for verdict in verdicts),
        observed,
        seqs=seqs,
        run_ids=runs,
    )


def _check_turn_outcome(ctx: _Attempt, check: CheckDef) -> CheckResult:
    expect = check.params["expect"]
    at = check.params.get("at", "all")
    ended = [e for e in ctx.events if e.type is EventType.TURN_ENDED]
    selection = ended if at == "all" else ended[-1:]
    outcomes = [str(e.payload.get("outcome") or "") for e in selection]
    return _result(
        check,
        bool(outcomes) and all(outcome == expect for outcome in outcomes),
        outcomes,
        seqs=[e.seq for e in selection],
    )


def _check_steps_passed_min(ctx: _Attempt, check: CheckDef) -> CheckResult:
    count = check.params["count"]
    last = ctx.run_ids[-1] if ctx.run_ids else None
    view = ctx.runs.get(last, {}) if last else {}
    passed_count = int(view.get("steps", {}).get("passed", 0))
    seqs = [
        event.seq
        for event in ctx.events
        if last is not None
        and payload_run_id(event) == last
        and event.type is EventType.STEP_STATE_CHANGED
        and event.payload.get("to") == "passed"
    ]
    return _result(check, passed_count >= count, passed_count, seqs=seqs, run_ids=[last] if last else [])


def _check_verify_consistent(ctx: _Attempt, check: CheckDef) -> CheckResult:
    """audit.run_verification（D-032）复用：声称 vs 证据。"""
    last = ctx.run_ids[-1] if ctx.run_ids else None
    if last is None:
        return _result(check, False, {"problems": ["attempt 没有 run"]})
    view = run_verification(ctx.events, last)
    problems = list(view.get("problems") or [])
    seqs = [event.seq for event in ctx.events if payload_run_id(event) == last and event.type in _TERMINAL]
    return _result(
        check,
        bool(view) and view["consistent"],
        {"claimed": view.get("claimed"), "problems": problems},
        seqs=seqs,
        run_ids=[last],
    )


def _check_budget_within(ctx: _Attempt, check: CheckDef) -> CheckResult:
    observed = {key: ctx.metrics[key] for key in check.params}
    exceeded = {
        key: observed[key] for key in check.params if key in ctx.metrics and ctx.metrics[key] > check.params[key]
    }
    return _result(
        check,
        not exceeded,
        observed | {"exceeded": sorted(exceeded)},
        seqs=[e.seq for e in ctx.events if e.type is EventType.MODEL_CALLED],
        run_ids=list(ctx.run_ids),
    )


def _check_advice_delivered(ctx: _Attempt, check: CheckDef) -> CheckResult:
    deliveries = [e for e in ctx.events if e.type is EventType.ADVICE_DELIVERED]
    if not deliveries:
        return _result(check, False, None)
    payload = deliveries[-1].payload
    observed = {
        "mode": payload.get("mode"),
        # report 模式的真值在 delivery.fallback；顶层 fallback 只作兼容回落（RVW-20）。
        "fallback": (
            ((payload.get("delivery") or {}).get("fallback") or {}).get("bool")
            if (payload.get("delivery") or {}).get("fallback") is not None
            else (payload.get("fallback") or {}).get("bool")
        ),
    }
    params = check.params
    violations = []
    if "mode" in params and observed["mode"] != params["mode"]:
        violations.append("mode")
    if "fallback" in params and observed["fallback"] is not params["fallback"]:
        violations.append("fallback")
    return _result(check, not violations, observed | {"violations": violations}, seqs=[deliveries[-1].seq])


def _check_verification_steps(ctx: _Attempt, check: CheckDef) -> CheckResult:
    """D-062：某验证等级（contract / execution_only）的步骤数是否落在区间内。"""
    expected = str(check.params["verification"])
    latest: dict[str, str] = {}
    for event in ctx.events:
        if event.type is not EventType.STEP_VERIFIED:
            continue
        step_id = str((event.payload or {}).get("step_id") or "")
        if step_id:
            latest[step_id] = str((event.payload or {}).get("verification") or "")
    selected = [step_id for step_id, label in latest.items() if label == expected]
    count = len(selected)
    minimum = check.params.get("min")
    maximum = check.params.get("max")
    passed = (minimum is None or count >= minimum) and (maximum is None or count <= maximum)
    seqs = [
        event.seq
        for event in ctx.events
        if event.type is EventType.STEP_VERIFIED and str((event.payload or {}).get("step_id") or "") in selected
    ]
    return _result(check, passed, count, seqs=seqs)


def _check_step_started_max(ctx: _Attempt, check: CheckDef) -> CheckResult:
    """指定步骤的启动次数上限——复用键回归的信号：修复后未变的步不重跑。"""

    maximum = check.params["max"]
    if "step_id" in check.params:
        step_ids = {check.params["step_id"]}
    else:
        step_ids = {str(step.get("id") or "") for step in _plan_steps(ctx) if _matches_step(step, check.params)}
    selected = [
        event
        for event in ctx.events
        if event.type is EventType.STEP_STARTED and event.payload.get("step_id") in step_ids
    ]
    return _result(
        check,
        len(selected) <= maximum,
        {"steps": sorted(step_ids), "count": len(selected)},
        seqs=[event.seq for event in selected],
        run_ids=sorted({rid for event in selected if (rid := payload_run_id(event))}),
    )


def _check_event_count(ctx: _Attempt, check: CheckDef) -> CheckResult:
    etype = check.params["type"]
    selected = [e for e in ctx.events if e.type.value == etype]
    count = len(selected)
    passed = True
    if "exact" in check.params:
        passed = count == check.params["exact"]
    if "min" in check.params:
        passed = passed and count >= check.params["min"]
    if "max" in check.params:
        passed = passed and count <= check.params["max"]
    return _result(
        check,
        passed,
        count,
        seqs=[e.seq for e in selected],
        run_ids=sorted({rid for e in selected if (rid := payload_run_id(e))}),
    )


def _check_replay_consistent(ctx: _Attempt, check: CheckDef) -> CheckResult:
    return _result(check, ctx.replay_ok, ctx.fingerprint)


def _check_min_max(ctx: _Attempt, check: CheckDef) -> CheckResult:
    """计数类 check：某个事件出现的条数是否落在 [min, max]。"""

    mapping = {"approvals": EventType.APPROVAL_REQUESTED, "clarify_asked": EventType.CLARIFY_ASKED}
    selected = [e for e in ctx.events if e.type is mapping[check.kind]]
    count = len(selected)
    minimum = check.params.get("min")
    maximum = check.params.get("max")
    passed = (minimum is None or count >= minimum) and (maximum is None or count <= maximum)
    return _result(check, passed, count, seqs=[e.seq for e in selected])


_REGISTRY = {
    "run_verdict": _check_run_verdict,
    "turn_outcome": _check_turn_outcome,
    "steps_passed_min": _check_steps_passed_min,
    "verify_consistent": _check_verify_consistent,
    "budget_within": _check_budget_within,
    "approvals": _check_min_max,
    "clarify_asked": _check_min_max,
    "advice_delivered": _check_advice_delivered,
    "step_started_max": _check_step_started_max,
    "verification_steps": _check_verification_steps,
    "event_count": _check_event_count,
    "replay_consistent": _check_replay_consistent,
    "plan_steps_min": _check_plan_steps_min,
    "http_paths_prefix": _check_http_paths_prefix,
    "http_step_status": _check_http_step_status,
    "http_no_error_pass": _check_http_no_error_pass,
    "http_no_unresolved_binding": _check_http_no_unresolved_binding,
    "http_header_from_step": _check_http_header_from_step,
    "secret_absent": _check_secret_absent,
}

#: 两张表必须同步：validator 漏一项会让坏任务混进来，checker 漏一项会 KeyError。
assert _KIND_SPECS.keys() == _REGISTRY.keys()  # noqa: S101 - 启动期机械护栏，双表漂移必须立即炸


def score_attempt(events: Iterable[Event], task: TaskDef) -> AttemptScore:
    """给一次 attempt 的事件流打分：runner 级不变量 + 任务的 checks + 四维。

    重放一致性（I1）在这里复查：fold 两次指纹必须相等——不一致或 fold
    失败时整个 attempt 直接判 fail（problem），不依赖 checks。
    """
    events = list(events)
    problems: list[str] = []
    fingerprint: str | None = None
    try:
        world = fold(events)
        fingerprint = world.fingerprint()
        if fingerprint != fold(events).fingerprint():
            problems.append("replay_inconsistent: 两次 fold 指纹不一致")
    except Exception as exc:  # fold 失败 = 重放性质已破，本身就是事实
        fingerprint = None
        problems.append(f"replay_inconsistent: fold 失败（{exc!r}）")

    run_ids, terminal = _run_skeleton(events)
    session = session_metrics(events)
    runs = {run_id: run_metrics(events, run_id) for run_id in run_ids}
    metrics = _four_dim(events, session, runs)
    ctx = _Attempt(
        events=tuple(events),
        run_ids=tuple(run_ids),
        terminal=terminal,
        session=session,
        runs=runs,
        metrics=metrics,
        fingerprint=fingerprint,
        replay_ok=not problems,
    )
    checks = tuple(_REGISTRY[check.kind](ctx, check) for check in task.checks)
    verdict = "pass" if not problems and all(c.passed for c in checks) else "fail"
    return AttemptScore(verdict=verdict, checks=checks, metrics=metrics, problems=tuple(problems))


def score_task(attempts: Iterable[AttemptScore], task: TaskDef) -> TaskScore:
    """pass^k（路线图 15 §3.1）：连续 k 次全部 pass 才算 passed——pass@k
    会掩盖不稳定性。"""
    attempt_tuple = tuple(attempts)
    verdict = "passed" if attempt_tuple and all(a.verdict == "pass" for a in attempt_tuple) else "failed"
    return TaskScore(task_id=task.task_id, verdict=verdict, k=task.k, attempts=attempt_tuple)


def corpus_aggregate(scores: dict[str, TaskScore]) -> dict[str, Any]:
    """语料级聚合：任务 / attempt 双口径通过率。"""
    task_list = list(scores.values())
    tasks_total = len(task_list)
    tasks_passed = sum(1 for score in task_list if score.verdict == "passed")
    attempts_total = sum(len(score.attempts) for score in task_list)
    attempts_passed = sum(1 for score in task_list for attempt in score.attempts if attempt.verdict == "pass")
    return {
        "tasks_total": tasks_total,
        "tasks_passed": tasks_passed,
        "task_pass_rate": (tasks_passed / tasks_total) if tasks_total else None,
        "attempts_total": attempts_total,
        "attempts_passed": attempts_passed,
        "attempt_pass_rate": (attempts_passed / attempts_total) if attempts_total else None,
    }


# --------------------------------------------------------------------------- #
# 对照协议（compare）
# --------------------------------------------------------------------------- #


def _task_metrics(entry: dict[str, Any]) -> dict[str, Any]:
    """任务级四维：优先顶层 metrics，否则取最后一个 attempt 的 metrics。"""
    metrics = entry.get("metrics")
    if metrics:
        return dict(metrics)
    attempts = entry.get("attempts") or []
    if attempts:
        return dict((attempts[-1] or {}).get("metrics") or {})
    return {}


def _passed_count(tasks: dict[str, dict[str, Any]]) -> int:
    return sum(1 for entry in tasks.values() if entry.get("verdict") == "passed")


def _rates(tasks: dict[str, dict[str, Any]]) -> tuple[float | None, float | None]:
    total = len(tasks)
    if not total:
        return None, None
    task_rate = _passed_count(tasks) / total
    attempts = [a for entry in tasks.values() for a in (entry.get("attempts") or [])]
    attempt_rate = sum(1 for a in attempts if a.get("verdict") == "pass") / len(attempts) if attempts else None
    return task_rate, attempt_rate


def _config_diff(fp_a: dict[str, Any], fp_b: dict[str, Any]) -> list[str]:
    """config 清单差异：内容有变（或单边缺失）的文件，归因到具体改动。"""
    files_a = fp_a.get("config_files") or {}
    files_b = fp_b.get("config_files") or {}
    return sorted(name for name in set(files_a) | set(files_b) if files_a.get(name) != files_b.get(name))


def compare_reports(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """对照两份报告：verdict 变化 + 四维 delta + 指纹差异。

    fail-closed：``eval_tasks_hash`` / ``schema_version`` 不一致即拒绝——
    不同语料或不同事件形状上的分数不可比。对照只陈列差异，不产生"通过 / 合入"结论（I7）。
    """
    fp_a = dict(baseline.get("fingerprint") or {})
    fp_b = dict(candidate.get("fingerprint") or {})
    if fp_a.get("schema_version") != fp_b.get("schema_version"):
        raise EvalError(
            "schema_version 不一致：两份报告来自不同事件形状，拒绝对比"
            f"（{fp_a.get('schema_version')!r} vs {fp_b.get('schema_version')!r}）"
        )
    if fp_a.get("eval_tasks_hash") != fp_b.get("eval_tasks_hash"):
        raise EvalError(
            "eval_tasks_hash 不一致：两份报告来自不同任务集，拒绝对比"
            f"（{fp_a.get('eval_tasks_hash')!r} vs {fp_b.get('eval_tasks_hash')!r}）"
        )
    tasks_a: dict[str, dict[str, Any]] = baseline.get("tasks") or {}
    tasks_b: dict[str, dict[str, Any]] = candidate.get("tasks") or {}

    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    for task_id in sorted(set(tasks_a) | set(tasks_b)):
        entry_a = tasks_a.get(task_id)
        entry_b = tasks_b.get(task_id)
        verdict_a = entry_a.get("verdict") if entry_a else None
        verdict_b = entry_b.get("verdict") if entry_b else None
        if verdict_a == "passed" and verdict_b != "passed":
            regressions.append({"task_id": task_id, "from": verdict_a, "to": verdict_b})
        elif verdict_a != "passed" and verdict_b == "passed":
            improvements.append({"task_id": task_id, "from": verdict_a, "to": verdict_b})

    deltas: dict[str, dict[str, Any]] = {}
    for task_id in sorted(set(tasks_a) & set(tasks_b)):
        metrics_a = _task_metrics(tasks_a[task_id])
        metrics_b = _task_metrics(tasks_b[task_id])
        deltas[task_id] = {
            "metrics": {
                key: {
                    "a": metrics_a.get(key),
                    "b": metrics_b.get(key),
                    "delta": (
                        metrics_b[key] - metrics_a[key]
                        if key in metrics_a and key in metrics_b and _is_num(metrics_a[key]) and _is_num(metrics_b[key])
                        else None
                    ),
                }
                for key in sorted(set(metrics_a) | set(metrics_b))
            }
        }

    rate_a, attempt_rate_a = _rates(tasks_a)
    rate_b, attempt_rate_b = _rates(tasks_b)
    return {
        "baseline": fp_a,
        "candidate": fp_b,
        "regressions": regressions,
        "improvements": improvements,
        "task_deltas": deltas,
        "config_changed_files": _config_diff(fp_a, fp_b),
        "corpus": {
            "tasks_total": len(set(tasks_a) | set(tasks_b)),
            "tasks_passed": {"a": _passed_count(tasks_a), "b": _passed_count(tasks_b)},
            "task_pass_rate": {"a": rate_a, "b": rate_b},
            "attempt_pass_rate": {"a": attempt_rate_a, "b": attempt_rate_b},
        },
    }
