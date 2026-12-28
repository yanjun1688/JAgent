"""JAgent v8 · 一步执行。

Executor 的职责只有一个：把「一次工具调用」变成「一条可回放的事实」。
四条规则决定了这里的形状：

* **先算身份，再发 STEP_STARTED。** `idempotency_key` 必须在调用之前落盘，
  否则进程死在调用中途时，日志里没有「这一步开始了」的证据。
* **工具异常不是进程崩溃。** 捕获成 `ToolResult(ok=False, error_code="tool_exception")`，
  让失败分类器去判是不是可以重试——抛穿会让一次坏调用毁掉整个 run 的账。
* **全量进 artifact，截断进观测。** 事件要小（stdout/stderr 截到 4000 字符），
  证据要全（artifact 里是原文，按 sha256 寻址）。
* **非零退出码不是错误。** 它和 stdout/stderr 一样只是观测，判不判由合同决定。
* **读回是执行事实，不是验证。** 工具合同声明 `ReadBackSpec` 时，执行器按固定
  策略读回一次并把结果写进观测；合同后置条件是否通过由 Verifier 判（D-062）。

Executor 不判 pass/fail，也不读 `step.verify`。判定属于 verifier。
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from pathlib import Path
from typing import Any, cast

from .. import logsupport
from ..contracts import (
    ArtifactRef,
    Budget,
    EventType,
    ReadBackKind,
    RedactRules,
    Step,
    StepOutcome,
    ToolResult,
    ToolSpec,
    canonical_json,
    digest_of,
)
from ..evidence import evidence_from_args
from ..reference_path import Reference, find_references
from .artifacts import ArtifactIntegrityError, ArtifactStore
from .binding import BindingError, coerce_to_schema, resolve_reference
from .cache import ReadOnlyToolCache
from .cancellation import bind_cancel_event
from .contract_snapshot import verify as verify_contract
from .registry import ToolRegistry
from .writer import Writer

#: 观测里 stdout/stderr 保留的字符数。全文在 artifact 里。
_OBS_LIMIT = 4000
#: 跨步绑定从 ArtifactStore 读全量 data 时的单产物上限（防 OOM）。
_BIND_ARTIFACT_MAX_BYTES = 10 * 1024 * 1024


def _idempotency_key(run_id: str, step_id: str, args_hash: str) -> str:
    """`sha256(run_id | step_id | args_hash)`：一步的身份只由这三样决定。"""
    material = f"{run_id}|{step_id}|{args_hash}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _jsonable(value: Any) -> Any:
    """把工具返回的 data 收敛成可 JSON 的值。

    观测要写进事件，事件要能序列化；一个返回了 `Path` 的工具不该让整条日志写不下去。
    认不出的值降级成 `repr`——宁可观测里是字符串，也不要事件写一半。
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        # NaN/inf 在 JSON 里不可表示（BUG2-10）：观测收敛成 null——
        # 下游看到"没有值"，而不是一条写不进日志、投不出 API 的事件。
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return repr(value)


def _json_text(data: dict[str, Any]) -> str:
    try:
        return canonical_json(data)
    except (TypeError, ValueError):  # pragma: no cover - _jsonable 已经先收过一遍
        return repr(data)


_DROP = object()


def _walk_bounded(
    value: Any,
    *,
    value_chars: int,
    max_nodes: int,
    counter: list[int],
    truncated: list[str],
) -> Any:
    counter[0] += 1
    if counter[0] > max_nodes:
        truncated.append("nodes")
        return _DROP
    if isinstance(value, str) and len(value) > value_chars:
        truncated.append("string")
        return value[:value_chars]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            bound = _walk_bounded(
                item, value_chars=value_chars, max_nodes=max_nodes, counter=counter, truncated=truncated
            )
            if bound is not _DROP:
                out[str(key)] = bound
        return out
    if isinstance(value, list):
        out_list: list[Any] = []
        for item in value:
            bound = _walk_bounded(
                item, value_chars=value_chars, max_nodes=max_nodes, counter=counter, truncated=truncated
            )
            if bound is not _DROP:
                out_list.append(bound)
        return out_list
    return value


def _bounded_data(data: dict[str, Any], budget: Budget) -> tuple[dict[str, Any], list[str]]:
    """有界收下工具 data：保 JSON 结构与类型，超出部分记名后丢弃。"""

    value_chars = max(1, int(budget.observation_data_value_chars))
    total_chars = max(1, int(budget.observation_data_total_chars))
    max_nodes = max(1, int(budget.observation_data_max_nodes))

    while True:
        counter = [0]
        truncated: list[str] = []
        bounded: dict[str, Any] = {}
        for key, item in data.items():
            bound = _walk_bounded(
                item, value_chars=value_chars, max_nodes=max_nodes, counter=counter, truncated=truncated
            )
            if bound is not _DROP:
                bounded[str(key)] = bound
        if len(_json_text(bounded)) <= total_chars:
            return bounded, truncated
        if value_chars == 1 and max_nodes == 1:
            return {}, [*truncated, "total"]
        value_chars = max(1, value_chars // 2)
        max_nodes = max(1, max_nodes // 2)


def _observations(result: ToolResult, data: dict[str, Any], *, budget: Budget, step_id: str) -> dict[str, Any]:
    """断言能看到的全部事实：先收有界 data，再写受信进程事实（不可被工具覆盖）。"""

    bounded, truncated = _bounded_data(data, budget)
    collisions = sorted(name for name in bounded if name in _RESERVED_OBSERVATIONS)
    if collisions or truncated:
        logsupport.warn(
            "tool data bounded",
            step=step_id,
            reserved_keys=collisions or "-",
            truncated=sorted(set(truncated)) or "-",
        )
    observations = {key: value for key, value in bounded.items() if key not in _RESERVED_OBSERVATIONS}
    observations["ok"] = bool(result.ok)
    observations["exit_code"] = result.exit_code
    observations["stdout"] = (result.stdout or "")[:_OBS_LIMIT]
    observations["stderr"] = (result.stderr or "")[:_OBS_LIMIT]
    return observations


#: 读回观测名：由执行器按合同策略写入，不是工具自报（来源固定 read_back）。
READ_BACK_OBSERVATION = "completion_matched"

#: 受信进程事实：工具 data 不得覆盖；读回事实仍在最后单独写入。
_RESERVED_OBSERVATIONS = frozenset({"ok", "exit_code", "stdout", "stderr", READ_BACK_OBSERVATION})


def _read_back(spec: ToolSpec, args: dict[str, Any], workspace: Path) -> bool | None:
    """按工具合同执行固定读回策略；无法判定 → None（不伪造结论）。

    D-062：执行器只认识 ``ReadBackKind`` 的两种固定实现，不认识任何工具名。
    新工具要读回对账，只加 ``ReadBackSpec`` 数据，不在这里加分支。
    路径一律按冻结的 step.args 做 workspace containment 校验。
    """
    read_back = spec.read_back
    if read_back is None:
        return None
    path = args.get(read_back.path_arg)
    if not isinstance(path, str):
        return None
    root = workspace.resolve()
    target = (root / path).resolve()
    if target != root and root not in target.parents:
        return None
    try:
        if read_back.kind is ReadBackKind.FILE_CONTENT:
            expected = args.get(read_back.expected_arg)
            if isinstance(expected, (dict, list)):
                expected = json.dumps(expected, ensure_ascii=False, indent=2)
            elif not isinstance(expected, str):
                return None
            return target.read_text(encoding="utf-8") == expected
        if read_back.kind is ReadBackKind.PATH_ABSENT:
            return not target.exists()
    except (OSError, UnicodeDecodeError):
        return None
    return None


def _read_back_observation(
    spec: ToolSpec | None, args: dict[str, Any], result: ToolResult, workspace: Path
) -> dict[str, Any]:
    """工具成功且有读回合同时记一条观测；结果在 `_observations` 之后写入，覆盖自报同名字段。"""
    if spec is None or not result.ok or spec.read_back is None:
        return {}
    matched = _read_back(spec, args, workspace)
    return {} if matched is None else {READ_BACK_OBSERVATION: matched}


def _contains_binding(value: Any) -> bool:
    if isinstance(value, str):
        return bool(find_references(value))
    if isinstance(value, dict):
        return any(_contains_binding(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_binding(item) for item in value)
    return False


def _bind_reference(reference: Reference, observations: dict[str, dict[str, Any]]) -> Any:
    """按已解析的引用从观测里取值；诊断由 `reference_path` 统一渲染。"""
    return resolve_reference(reference, observations)


def _bind_value(value: Any, observations: dict[str, dict[str, Any]]) -> Any:
    """整串占位符保留原类型；嵌在长字符串里按字符串替换。"""
    if isinstance(value, str):
        stripped = value.strip()
        whole = find_references(stripped)
        if len(whole) == 1 and whole[0].start == 0 and whole[0].end == len(stripped):
            return _bind_reference(whole[0].reference, observations)
        matches = find_references(value)
        if not matches:
            return value
        pieces: list[str] = []
        cursor = 0
        for match in matches:
            pieces.append(value[cursor : match.start])
            pieces.append(str(_bind_reference(match.reference, observations)))
            cursor = match.end
        pieces.append(value[cursor:])
        return "".join(pieces)
    if isinstance(value, dict):
        return {key: _bind_value(item, observations) for key, item in value.items()}
    if isinstance(value, list):
        return [_bind_value(item, observations) for item in value]
    return value


class Executor:
    def __init__(
        self,
        registry: ToolRegistry,
        artifacts: ArtifactStore,
        writer: Writer,
        *,
        workspace: Path,
        budget: Budget | None = None,
        cancel: threading.Event | None = None,
        redact_rules: RedactRules | None = None,
        tool_cache: ReadOnlyToolCache | None = None,
    ) -> None:
        self.registry = registry
        self.artifacts = artifacts
        self.writer = writer
        self.workspace = Path(workspace)
        self.budget = budget or Budget()
        self.cancel = cancel
        self.redact_rules = redact_rules
        self.tool_cache = tool_cache

    # ------------------------------------------------------------------ api --
    def run_step(self, run_id: str, step: Step, attempt: int = 1) -> StepOutcome:
        raw_args = dict(step.args or {})
        args_hash = digest_of(raw_args)
        idempotency_key = _idempotency_key(run_id, step.id, args_hash)

        self.writer.emit(
            EventType.STEP_STARTED,
            {"step_id": step.id, "attempt": attempt, "idempotency_key": idempotency_key},
            run_id=run_id,
            step_id=step.id,
        )
        logsupport.event(
            "step started",
            run=run_id,
            step=step.id,
            attempt=attempt,
            tool=step.tool,
            args=logsupport.short(raw_args),
            detail=logsupport.blocks(("args", raw_args)),
        )
        step_started = time.perf_counter()

        # 缺口 4：契约快照复核——冻结后工具被换，或快照缺失/异前缀 → 派发即拒，工具不跑。
        spec = self._spec(step)
        bound_args = raw_args
        bound_args_excerpt = ""
        bound_args_digest = ""
        frozen = self.writer.tool_snapshot(run_id)
        if not verify_contract(frozen, self.registry.specs()):
            result = ToolResult(ok=False, error_code="tool_contract_changed")
        else:
            try:
                bound_args = self._bind_args(run_id, raw_args)
                # 绑定后按工具声明的类型对齐：模型写 `{{t2.stdout}}` 得到的是带换行的字符串，
                # 而工具要 integer（B14）。
                bound_args = coerce_to_schema(bound_args, getattr(spec, "args_schema", None))
                bound_args_excerpt, bound_args_digest = evidence_from_args(bound_args, redact_rules=self.redact_rules)
                result = self._invoke(run_id, step, bound_args)
            except BindingError as exc:
                result = ToolResult(ok=False, error_code="invalid_args", error_message=f"binding failed: {exc}")
        data = _jsonable(result.data or {})
        artifact_refs, data_artifact_id = self._write_artifacts(run_id, step.id, result, data)
        observations = _observations(result, data, budget=self.budget, step_id=step.id)
        # 读回对账：在 _observations 之后写，覆盖工具自报的同名字段——不可伪造。
        observations.update(_read_back_observation(spec, bound_args, result, self.workspace))
        duration_ms = int((time.perf_counter() - step_started) * 1000)

        self.writer.emit(
            EventType.STEP_FINISHED,
            {
                "step_id": step.id,
                "status": "ok" if result.ok else "failed",
                "error_code": result.error_code,
                "artifact_refs": list(artifact_refs),
                "bound_args_excerpt": bound_args_excerpt,
                "bound_args_digest": bound_args_digest,
                "data_artifact_id": data_artifact_id,
                "observations": observations,
                "attempt": attempt,
                "error_message": result.error_message,
                "duration_ms": duration_ms,
            },
            run_id=run_id,
            step_id=step.id,
        )
        outputs = logsupport.blocks(
            ("stdout", observations.get("stdout")),
            ("stderr", observations.get("stderr")),
            ("data", data),
            ("error", result.error_message),
        )
        if result.ok:
            logsupport.event(
                "step finished",
                run=run_id,
                step=step.id,
                ms=duration_ms,
                exit_code=result.exit_code,
                detail=outputs,
            )
        else:
            logsupport.warn(
                "step FAILED",
                run=run_id,
                step=step.id,
                ms=duration_ms,
                error_code=result.error_code,
                error=result.error_message or observations,
                detail=outputs,
            )

        return StepOutcome(
            ok=result.ok,
            observations=observations,
            artifact_refs=artifact_refs,
            error_code=result.error_code,
            error_message=result.error_message,
            attempt=attempt,
        )

    # -------------------------------------------------------------- helpers --
    def _bind_args(self, run_id: str, args: dict[str, Any]) -> dict[str, Any]:
        """把 `{{step_id.path}}` 换成前序步骤的观测值。

        数据源是事件日志里的 STEP_FINISHED（不是内存），所以恢复后重跑同一步
        也能解析；取不到就抛 `BindingError`，让这一步以 invalid_args 失败。
        """
        if not _contains_binding(args):
            return args
        observations = self._observations_by_step(run_id)
        return cast(dict[str, Any], _bind_value(args, observations))

    def _load_step_data(self, data_aid: str) -> dict[str, Any] | None:
        try:
            size = self.artifacts.size(data_aid)
        except (FileNotFoundError, ValueError):
            return None
        if size > _BIND_ARTIFACT_MAX_BYTES:
            return None
        try:
            raw = self.artifacts.get_text(data_aid)
        except ArtifactIntegrityError as exc:
            raise BindingError(f"artifact integrity failed for {data_aid}: {exc}") from None
        except (FileNotFoundError, ValueError):
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _observations_by_step(self, run_id: str) -> dict[str, dict[str, Any]]:
        by_step: dict[str, dict[str, Any]] = {}
        for event in self.writer.store.read(run_id=run_id):
            if event.type is not EventType.STEP_FINISHED:
                continue
            step_id = event.payload.get("step_id")
            if not isinstance(step_id, str):
                continue
            obs = dict(event.payload.get("observations") or {})
            data_aid = event.payload.get("data_artifact_id")
            if isinstance(data_aid, str) and data_aid:
                full_data = self._load_step_data(data_aid)
                if full_data is not None:
                    for key, value in full_data.items():
                        if key not in _RESERVED_OBSERVATIONS:
                            obs[key] = value
            by_step[step_id] = obs
        return by_step

    def _spec(self, step: Step) -> ToolSpec | None:
        """取这一步的工具契约；快照复核与类型对齐都要用，缺失时返回 None。"""
        try:
            return self.registry.get(step.tool)
        except KeyError:
            return None

    def _invoke(self, run_id: str, step: Step, args: dict[str, Any]) -> ToolResult:
        try:
            spec = self.registry.get(step.tool)
            cacheable = self.tool_cache is not None and spec.readonly and not step.tool.startswith("fs.")
            if cacheable and self.tool_cache is not None:
                cached = self.tool_cache.get(step.tool, spec.version, args)
                if cached is not None:
                    return cached
            with bind_cancel_event(self.cancel):
                result = self.registry.call(step.tool, args, workspace=self.workspace, timeout=spec.timeout_s)
            if cacheable and self.tool_cache is not None and result.ok:
                self.tool_cache.put(step.tool, spec.version, args, result)
            return result
        except Exception as exc:  # 工具抛异常 = 一次可记录的工具失败，不是进程失败
            # 日志带完整堆栈：异常文本往往不进 observations（如 MCP 工具把
            # stderr 吞掉），这里是"为什么失败"的第一现场（D-039）。
            logsupport.fail(
                "tool exception",
                run=run_id,
                step=step.id,
                tool=step.tool,
                error=f"{type(exc).__name__}: {exc}",
                exc=True,
            )
            return ToolResult(
                ok=False,
                error_code="tool_exception",
                error_message=f"{type(exc).__name__}: {exc}",
            )

    def _write_artifacts(
        self,
        run_id: str,
        step_id: str,
        result: ToolResult,
        data: dict[str, Any],
    ) -> tuple[tuple[str, ...], str | None]:
        all_refs: list[ArtifactRef] = list(result.artifacts)
        if result.stdout:
            all_refs.append(self.artifacts.put_text(result.stdout, mime="text/plain; charset=utf-8"))
        if result.stderr:
            all_refs.append(self.artifacts.put_text(result.stderr, mime="text/plain; charset=utf-8"))
        data_artifact_id: str | None = None
        if data:
            data_ref = self.artifacts.put_text(_json_text(data), mime="application/json")
            data_artifact_id = data_ref.artifact_id
            all_refs.append(data_ref)

        refs: list[str] = []
        for ref in all_refs:
            if ref.artifact_id in refs:  # 去重（如 stdout == stderr 或预存产物重复）
                continue
            refs.append(ref.artifact_id)
            self.writer.emit(
                EventType.ARTIFACT_WRITTEN,
                {
                    "artifact_id": ref.artifact_id,
                    "sha256": ref.sha256,
                    "bytes": ref.nbytes,
                    "mime": ref.mime,
                },
                run_id=run_id,
                step_id=step_id,
            )
        return tuple(refs), data_artifact_id
