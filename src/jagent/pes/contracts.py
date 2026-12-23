"""JAgent v8 · contracts.

只放类型，不放行为。`agent/` 与 `harness/` 都只依赖这个文件，互相不认识。

设计约束（来自架构图的 16 个框 + Session）：
- 一个 run 的产物是 Result。
- 步级验证（verify）是二值 pass/fail，判不了按 fail（evidence_missing）；
  事实块由代码写，解读由模型写且不参与判定。
- 每一步都带 verify 断言，断言由代码求值，模型不参与。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, fields
from enum import StrEnum
from typing import Any

#: D-062 起事件形状与旧日志不兼容（verify.expr 已删除）；2 = 新形状。
#: B10：run_id 列退役、身份只放 payload，旧事件库必须清除；3 = 单身份形状。
#: 事件/契约版本。4：B 级清理删掉了 14 个 V8 事件类型；旧行仍按 3 读。
SCHEMA_VERSION = 4


# --------------------------------------------------------------------------- #
# canonical / hashing（vendored from harness/layers/kernel/canonical.py，纯函数）
# --------------------------------------------------------------------------- #


def _normalize(value: Any) -> Any:
    if isinstance(value, bool):  # bool 是 int 的子类，必须先判
        return value
    if isinstance(value, int):
        # 转成 float 会在 2^53 以上丢失精度，让两笔不同的大整数金额得到同一摘要（RVW-24/25）。
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str) or value is None:
        return value
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise TypeError(f"canonical JSON requires string keys, got {type(key).__name__}")
        return {key: _normalize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    raise TypeError(f"cannot canonically encode {type(value).__name__}")


def canonical_json(value: Any) -> str:
    return json.dumps(
        _normalize(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def digest_of(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# 事件
# --------------------------------------------------------------------------- #


class EventType(StrEnum):
    # 澄清
    CLARIFY_ASKED = "clarify.asked"
    # 计划
    PLAN_PROPOSED = "plan.proposed"
    PLAN_REJECTED = "plan.rejected"
    PLAN_FROZEN = "plan.frozen"
    # 执行
    STEP_STARTED = "step.started"
    STEP_FINISHED = "step.finished"
    ARTIFACT_WRITTEN = "artifact.written"
    STEP_VERIFIED = "step.verified"
    FAILURE_CLASSIFIED = "failure.classified"
    BUDGET_CONSUMED = "budget.consumed"
    # 人工
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RECEIVED = "approval.received"
    APPROVAL_RESOLVED = "approval.resolved"
    RUN_SUSPENDED = "run.suspended"
    RUN_RESUMED = "run.resumed"
    # 终态与投递
    RUN_STARTED = "run.started"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"
    #: 用户取消（架构 §2：用户 / 人工确认中心取消）。终态，无出边；
    #: 载荷 {reason 必填, at_step 可选}——没有理由的取消不允许落账本（D-028）。
    RUN_CANCELLED = "run.cancelled"
    #: 取消**请求**（非终态）：执行体在阶段边界看到它才自己收口，避免
    #: "终态先落地、执行体还在写事件"把流写脏（B2）。
    CANCEL_REQUESTED = "cancel.requested"
    # 拒绝留痕：run 级非法转移也是事实（§2「拒绝本身也落事件」），但**不改投影**。
    RUN_TRANSITION_REJECTED = "run.transition_rejected"
    #: 可观测性（D-031 S1）：一次模型调用的观测事实。prompt/回复全文落产物库，
    #: 事件里只留 purpose、token、耗时、长度与 artifact_id——Run 原语的采集面。
    MODEL_CALLED = "model.called"

    # ── PES 三段式编排（D-PES-001..015）：不改变上面任何一条的语义，只加事实面。
    #: 请求入口：请求级容器建立，落阶段版本与 AB 桶，回放的起点。
    CONTEXT_CREATED = "context.created"
    #: 阶段边界。stage ∈ {planning, executing, summarizing}。
    STAGE_STARTED = "stage.started"
    STAGE_FINISHED = "stage.finished"
    #: Planning 的确定性兜底（rule_planner）被使用。
    PLAN_DEGRADED = "plan.degraded"
    #: 计划修订（承诺策略裁决后）：kind ∈ {repair, replan}，带损伤深度与失效范围。
    PLAN_REVISED = "plan.revised"
    #: 承诺策略的一次裁决：decision ∈ {retry, repair, replan, abandon, escalate}。
    COMMITMENT_DECIDED = "commitment.decided"
    #: 收口产物：结论 + 理由（sourced / inferred 计数）。
    SUMMARY_RENDERED = "summary.rendered"
    #: 写回系统的凭证（条件必达：计划含副作用能力时）。
    WRITEBACK_COMMITTED = "writeback.committed"

    # ── E5 宏观多轮 Job 层：只描述跨 Epoch 的宏观生命周期，不带 run_id。
    JOB_STARTED = "job.started"
    JOB_EPOCH_STARTED = "job.epoch_started"
    JOB_CHECKPOINT = "job.checkpoint"
    JOB_DECIDED = "job.decided"
    JOB_ROLLUP = "job.rollup"
    JOB_FINISHED = "job.finished"


#: Job 层事件：payload 只带 job_id（不带 run_id），由 jobs 层解释。
JOB_EVENT_TYPES: frozenset[EventType] = frozenset(
    {
        EventType.JOB_STARTED,
        EventType.JOB_EPOCH_STARTED,
        EventType.JOB_CHECKPOINT,
        EventType.JOB_DECIDED,
        EventType.JOB_ROLLUP,
        EventType.JOB_FINISHED,
    }
)


#: 每个事件必须具备的 payload 字段（多可以，少不行）。
REQUIRED_FIELDS: dict[EventType, tuple[str, ...]] = {
    EventType.CLARIFY_ASKED: ("round", "kind", "questions"),
    EventType.PLAN_PROPOSED: ("plan", "plan_hash", "attempt"),
    #: 首次草案用 `attempt`，replan 被拒用 `plan_version`（二选一，见 validate_draft）。
    EventType.PLAN_REJECTED: ("issues", "plan_hash"),
    EventType.PLAN_FROZEN: ("plan", "plan_hash", "version"),
    EventType.STEP_STARTED: ("step_id", "attempt", "idempotency_key"),
    EventType.STEP_FINISHED: ("step_id", "status", "artifact_refs"),
    EventType.ARTIFACT_WRITTEN: ("artifact_id", "sha256", "bytes"),
    EventType.STEP_VERIFIED: ("step_id", "result", "checks", "verification"),
    EventType.MODEL_CALLED: ("purpose", "tokens_in", "tokens_out", "duration_ms"),
    EventType.FAILURE_CLASSIFIED: ("step_id", "class", "error_code"),
    EventType.BUDGET_CONSUMED: ("kind", "delta", "total"),
    EventType.APPROVAL_REQUESTED: ("step_id", "token", "payload_hash", "expires_at"),
    EventType.APPROVAL_RECEIVED: ("token", "decision"),
    EventType.APPROVAL_RESOLVED: ("token", "applied"),
    EventType.RUN_SUSPENDED: ("at_step",),
    EventType.RUN_RESUMED: ("from_seq",),
    EventType.RUN_STARTED: ("run_id", "kind", "env"),
    EventType.RUN_COMPLETED: ("result",),
    EventType.RUN_FAILED: ("reason",),
    EventType.RUN_CANCELLED: ("reason",),
    EventType.CANCEL_REQUESTED: ("reason",),
    EventType.RUN_TRANSITION_REJECTED: ("from", "to", "reason", "illegal"),
    # ── PES（D-PES-001..015）。
    EventType.CONTEXT_CREATED: ("request_id", "stage_versions"),
    EventType.STAGE_STARTED: ("stage", "stage_version"),
    EventType.STAGE_FINISHED: ("stage", "stage_version", "duration_ms", "ok"),
    EventType.PLAN_DEGRADED: ("reason",),
    EventType.PLAN_REVISED: ("plan", "plan_hash", "version", "kind", "invalidated"),
    EventType.COMMITMENT_DECIDED: ("step_id", "decision", "damage", "threshold", "plan_version"),
    EventType.SUMMARY_RENDERED: ("generated_by", "sourced_count", "inferred_count"),
    EventType.WRITEBACK_COMMITTED: ("target", "payload_digest"),
    # ── E5 Job 层。
    EventType.JOB_STARTED: ("job_id", "goal", "max_epochs"),
    EventType.JOB_EPOCH_STARTED: ("job_id", "epoch", "epoch_run_id"),
    EventType.JOB_CHECKPOINT: ("job_id", "epoch", "checkpoint", "checkpoint_digest"),
    EventType.JOB_DECIDED: ("job_id", "epoch", "decision", "reason"),
    EventType.JOB_ROLLUP: ("job_id", "rollup", "rollup_digest"),
    EventType.JOB_FINISHED: ("job_id", "outcome", "reason", "epochs_used"),
}


@dataclass(frozen=True)
class EventDraft:
    """写之前的草稿：store 负责补 seq / event_id / ts。"""

    type: EventType
    payload: dict[str, Any]
    session_id: str
    step_id: str | None = None


@dataclass(frozen=True)
class Event:
    """写之后的事实。seq 全局单调，digest 覆盖前一条，用于重放比对。"""

    event_id: str
    seq: int
    type: EventType
    payload: dict[str, Any]
    session_id: str
    step_id: str | None
    at: float
    schema_version: int = SCHEMA_VERSION
    digest: str = ""


def payload_run_id(event: Event | EventDraft) -> str | None:
    """run 身份的唯一读法：从 payload 取，缺失/非法视为没有 run。

    写侧由 Writer 集中注入，读侧（store/fold/守卫/投影）一律走这里；
    run_id 列已删除，任何第二份身份副本都会重新引入 B10 的分叉。
    """
    value = event.payload.get("run_id")
    return value if isinstance(value, str) and value else None


def payload_job_id(event: Event | EventDraft) -> str | None:
    """Job 身份的唯一读法；与 run_id 分开，避免 Job 事件进入 Run 状态机。"""
    value = event.payload.get("job_id")
    return value if isinstance(value, str) and value else None


def _is_positive_int(value: object) -> bool:
    """正整数的严格判定（bool 是 int 子类，不能混进来）。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _validate_job_draft(draft: EventDraft) -> None:
    """Job 事件不得复用 run 身份；job_id 必填。"""
    if "run_id" in draft.payload:
        raise ValueError(f"{draft.type.value} is job-scoped and must not carry run_id")
    job_id = draft.payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise ValueError(f"{draft.type.value}.job_id must be a non-empty string")


def validate_draft(draft: EventDraft) -> None:
    if not isinstance(draft.type, EventType):
        raise ValueError(f"unknown event type: {draft.type!r}")
    if not isinstance(draft.payload, dict):
        raise ValueError(f"{draft.type.value}.payload must be a dict")
    missing = [key for key in REQUIRED_FIELDS.get(draft.type, ()) if key not in draft.payload]
    if missing:
        raise ValueError(f"{draft.type.value} is missing {', '.join(missing)}")
    if draft.type is EventType.PLAN_REJECTED:
        attempt = draft.payload.get("attempt")
        plan_version = draft.payload.get("plan_version")
        has_attempt = "attempt" in draft.payload
        has_version = "plan_version" in draft.payload
        if not has_attempt and not has_version:
            raise ValueError("plan.rejected needs attempt (首次草案) or plan_version (replan)")
        if has_attempt and not _is_positive_int(attempt):
            raise ValueError(f"plan.rejected.attempt must be a positive int, got {attempt!r}")
        if has_version and not _is_positive_int(plan_version):
            raise ValueError(f"plan.rejected.plan_version must be a positive int, got {plan_version!r}")
    if "run_id" in draft.payload:
        payload_id = draft.payload["run_id"]
        if not isinstance(payload_id, str) or not payload_id:
            raise ValueError(f"{draft.type.value}.run_id must be a non-empty string")
    if draft.type in JOB_EVENT_TYPES:
        _validate_job_draft(draft)


# --------------------------------------------------------------------------- #
# 计划与断言
# --------------------------------------------------------------------------- #


class VerificationKind(StrEnum):
    """一步的验证等级（D-062）——只描述代码核对到了什么，不描述语义对错。"""

    CONTRACT = "contract"  # 工具合同里声明的通用后置条件求值为真
    EXECUTION_ONLY = "execution_only"  # 没有合同后置条件，只确认工具执行成功
    NOT_APPLICABLE = "not_applicable"  # 跳过 / 未执行


class Provenance(StrEnum):
    """观测的来源（D-062）。自报值不得当作合同证据。"""

    SELF_REPORTED = "self_reported"  # 工具自报（ok 等）
    PROCESS = "process"  # 进程事实（exit_code 等）
    READ_BACK = "read_back"  # 执行后读回对账
    DATA = "data"  # 输出载荷（content/stdout/entries 等）


#: 合同证据可采信的观测来源：自报值（`self_reported`）不算完成证据。
TRUSTED_PROVENANCE: frozenset[Provenance] = frozenset({Provenance.PROCESS, Provenance.READ_BACK, Provenance.DATA})


def is_trusted_observation(spec: ToolSpec, name: str) -> bool:
    """观测已声明且来源可采信；规划期与运行期共用同一判断（D-062 R3）。"""

    return name in spec.observations and spec.observation_provenance.get(name) in TRUSTED_PROVENANCE


#: v1 后置条件库（D-062）：id → 允许的参数名。新增谓词必须同时改这里、文档与台账。
POSTCONDITION_PARAMS: dict[str, frozenset[str]] = {
    "exit_code_zero": frozenset(),
    "observation_present": frozenset({"name"}),
    "schema_valid": frozenset(),
    "read_back_matches": frozenset(),
}


@dataclass(frozen=True)
class PostconditionSpec:
    """工具合同里的一个通用后置条件；参数由工具作者声明，Planner 只选 id。

    ``params`` 是该后置条件的**默认参数**；``Verify.params`` 可以覆盖它们，
    但 plancheck 只接受本合同里出现过的键（不给 Planner 自由写表达式/查询）。
    """

    id: str
    params: dict[str, Any] = field(default_factory=dict)


class ReadBackKind(StrEnum):
    """数据化读回策略。执行器只有固定几种实现，不写 per-tool 函数。"""

    FILE_CONTENT = "file_content"  # 读回文件内容 == expected_arg
    PATH_ABSENT = "path_absent"  # 读回路径不存在


@dataclass(frozen=True)
class ReadBackSpec:
    """工具声明的读回策略；执行器按 kind 走固定实现。"""

    kind: ReadBackKind
    path_arg: str  # 从 step.args 取路径的参数名
    expected_arg: str = ""  # file_content 时：从 step.args 取期望内容的参数名


@dataclass(frozen=True)
class Verify:
    """一步的验证声明（D-062）：只选工具合同里声明的后置条件，不写表达式。

    ``params`` 可覆盖工具合同里的默认参数；``needs`` 仅用于声明这一步想读哪些
    观测（存在性检查），不再承担表达式求值。
    """

    postcondition: str
    params: dict[str, Any] = field(default_factory=dict)
    needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Step:
    id: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    verify: Verify | None = None
    gated: bool = False
    required: bool = True


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    version: int = 1


def step_to_dict(step: Step) -> dict[str, Any]:
    return {
        "id": step.id,
        "tool": step.tool,
        "args": step.args,
        "depends_on": list(step.depends_on),
        "verify": (
            None
            if step.verify is None
            else {
                "postcondition": step.verify.postcondition,
                "params": dict(step.verify.params),
                "needs": list(step.verify.needs),
            }
        ),
        "gated": step.gated,
        "required": step.required,
    }


def step_from_dict(data: dict[str, Any]) -> Step:
    """只读 D-062 之后的形状；旧 `verify.expr` 不迁移、不接受（数据已清除）。"""
    verify_raw = data.get("verify")
    verify = None
    if verify_raw:
        verify = Verify(
            postcondition=str(verify_raw["postcondition"]),
            params=dict(verify_raw.get("params") or {}),
            needs=tuple(verify_raw.get("needs") or ()),
        )
    return Step(
        id=data["id"],
        tool=data["tool"],
        args=dict(data.get("args") or {}),
        depends_on=tuple(data.get("depends_on") or ()),
        verify=verify,
        gated=bool(data.get("gated", False)),
        required=bool(data.get("required", True)),
    )


def plan_to_dict(plan: Plan) -> dict[str, Any]:
    return {
        "steps": [step_to_dict(s) for s in plan.steps],
        "version": plan.version,
    }


def plan_from_dict(data: dict[str, Any]) -> Plan:
    return Plan(
        steps=tuple(step_from_dict(s) for s in data["steps"]),
        version=int(data.get("version", 1)),
    )


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #


class SideEffect(StrEnum):
    NONE = "none"
    REVERSIBLE = "reversible"
    IRREVERSIBLE = "irreversible"


class Idempotency(StrEnum):
    KEYED = "keyed"  # 支持按 key 去重（可对账）
    NATURAL = "natural"  # 天然幂等（读）
    NONE = "none"  # 不可幂等，必须 gated


class FailureClass(StrEnum):
    TRANSIENT = "transient"
    ASSERTION = "assertion"
    DETERMINISTIC = "deterministic"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    args_schema: dict[str, Any]
    side_effect: SideEffect = SideEffect.NONE
    idempotency: Idempotency = Idempotency.NATURAL
    error_codes: tuple[str, ...] = ()
    timeout_s: float = 30.0
    readonly: bool = True
    description: str = ""
    #: 这个工具会产出哪些观测名。Planner 的 `needs` 只能引用这里声明过的名字，
    #: 这就是架构文档 §7.2 的 `needs ⊆ provides`。
    observations: tuple[str, ...] = ("ok",)
    #: 每个观测的来源（D-062）：缺声明 / `self_reported` 的观测不能当合同证据。
    observation_provenance: dict[str, Provenance] = field(default_factory=dict)
    #: 这个工具支持的通用后置条件（同一工具内 id 唯一）；空 = 只能 execution_only。
    postconditions: tuple[PostconditionSpec, ...] = ()
    #: observations 的 JSON Schema；没有 = schema_valid 不可用。
    observations_schema: dict[str, Any] | None = None
    #: 数据化读回策略；没有 = read_back_matches 不可用。
    read_back: ReadBackSpec | None = None
    #: MCP 等不透明工具：显式标记。不透明工具默认没有合同后置条件。
    opaque: bool = False


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    sha256: str
    nbytes: int
    mime: str
    path: str


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str = ""
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    artifacts: tuple[ArtifactRef, ...] = ()


@dataclass
class StepOutcome:
    """一步执行完的观测。Verifier 只读这里，不读工具的私有结构。"""

    ok: bool
    observations: dict[str, Any] = field(default_factory=dict)
    artifact_refs: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str = ""
    attempt: int = 1


@dataclass
class VerifyOutcome:
    passed: bool
    checks: tuple[dict[str, Any], ...] = ()
    reason: str = ""
    #: contract / execution_only（D-062）；工具失败时按已声明的合同等级记。
    verification: str = VerificationKind.EXECUTION_ONLY.value
    postcondition: str = ""


#: 失败分类的唯一依据：错误码 → 类别。没列到的一律按确定性处理。
ERROR_CLASS: dict[str, FailureClass] = {
    "timeout": FailureClass.TRANSIENT,
    "rate_limited": FailureClass.TRANSIENT,
    "upstream_5xx": FailureClass.TRANSIENT,
    "connection_reset": FailureClass.TRANSIENT,
    "not_found": FailureClass.DETERMINISTIC,
    "permission_denied": FailureClass.DETERMINISTIC,
    "command_not_found": FailureClass.DETERMINISTIC,
    "invalid_args": FailureClass.DETERMINISTIC,
    "sandbox_denied": FailureClass.DETERMINISTIC,
    "protected_target": FailureClass.DETERMINISTIC,
    "tool_exception": FailureClass.DETERMINISTIC,
}


def classify_error(error_code: str | None) -> FailureClass:
    # 工具失败但没有 error_code：这是工具实现缺陷/未知错误，不是"计划断言失败"。
    # 归成 assertion 会把它送进 repair，掩盖真实故障；fail-safe 归 deterministic。
    if error_code is None:
        return FailureClass.DETERMINISTIC
    return ERROR_CLASS.get(error_code, FailureClass.DETERMINISTIC)


# --------------------------------------------------------------------------- #
# 结果
# --------------------------------------------------------------------------- #


class RunStateError(RuntimeError):
    """run 状态/序号冲突的信号；API 只把这一类映射成 409。

    真正的存储/状态故障不该被误报成「已经处理过了」，所以不要直接抛 RuntimeError。
    """


class RunStatus(StrEnum):
    """run 的状态机取值（值与事件 payload 中的字符串逐字相同）。"""

    PLANNING = "planning"
    RUNNING = "running"
    WAITING_HUMAN = "waiting_human"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# --------------------------------------------------------------------------- #
# 预算 / 配置
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Budget:
    max_steps: int = 10
    max_wall_s: float = 120.0
    transient_per_step: int = 3
    max_repairs: int = 2
    max_plan_attempts: int = 3
    #: E5 渐进式工具披露：能力数 > 阈值才启用「索引 → 选择 → 按需展开」。
    tool_disclosure_threshold: int = 50
    #: 选择器额外展开的候选能力上限；固定核心能力不占该名额。
    tool_disclosure_max: int = 12
    #: 给选择器的每条 when_to_use 摘要字符上限。
    tool_disclosure_summary_chars: int = 160
    #: E5 宏观多轮：一个 Job 最多启动多少个 Epoch（一期默认 3，代码硬上限）。
    max_epochs: int = 6
    #: E5 长任务记忆：注入 Planning 的 Job 上下文总字符预算。
    job_context_chars: int = 12_000
    #: 未汇入 Rollup 的叶子 Checkpoint 超过此数后压缩旧范围（保留最新一个）。
    job_rollup_after_epochs: int = 3
    #: 对话记忆压缩：保留最近多少轮原文；待压缩旧轮达到条数/字符阈值才调模型。
    conversation_recent_turns: int = 4
    conversation_compact_after_turns: int = 12
    conversation_compact_chars: int = 4_000
    #: 注入 Planning 的对话记忆文本字符上限。
    conversation_memory_chars: int = 12_000
    max_clarify_rounds: int = 3
    #: 用户写进事件日志的文本上限（text / answers / comment / cancel reason）。
    user_input_chars: int = 2000
    #: 证据包最多带几步（只取尾部，足以支撑结论）。
    evidence_max_steps: int = 8
    #: 证据里每一步观测值的截断长度（MCP 载荷可能很大，事件日志不当缓存用）。
    evidence_clip_chars: int = 600
    #: run 收尾复述的事实预算（D-044/D-046）：报"结果"要能读到观测里的关键值，
    #: 不能沿用修复 prompt 的小预算（8 字段 × 120 字符）——实测会把行情价格剪没。
    delivery_max_steps: int = 12
    #: 事实包每个观测值的截断长度。
    delivery_observation_chars: int = 2000
    #: 事实包里单步观测（JSON）合计上限。
    delivery_observations_chars: int = 8000
    #: 工具 data 写进事件观测前的单字符串值上限（全文仍在产物库）。
    observation_data_value_chars: int = 4000
    #: 工具 data 写进事件观测前的 JSON 总字符上限。
    observation_data_total_chars: int = 8000
    #: 工具 data 写进事件观测前的节点上限（dict/list/scalar 合计）。
    observation_data_max_nodes: int = 256
    #: 已安装 skill 正文注入 planner prompt 的总字符预算（D-084）：按名排序确定性
    #: 累加，超出的 skill 只列名标"未注入"。0 = 完全不注入。
    skills_prompt_chars: int = 20000
    #: 单个 HTTP 响应体的捕获上限（M2/W1）：观测与产物只收脱敏后的截断全文，
    #: 防响应炸弹；超限部分如实标记 body_truncated，不吞也不爆。
    http_body_max_chars: int = 200000
    #: 允许跳过审批的工具名；只对 ``gated=False`` 的不可逆工具生效。
    #: ``gated=True`` 是步骤级硬闸门，优先级更高，本名单不能覆盖它。
    #: 产品里应该由用户在界面上逐次批准，而不是预先写死。
    auto_approve_tools: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> Budget:  # noqa: C901 - 配置严格校验逐字段报错
        """从外部配置构造预算；缺字段 / 多字段 / 类型不对都抛 ``ValueError``。

        这是配置的**加载入口**：字段必须齐全。不用 dataclass 的字段默认值兜底，
        否则漏写一项会静默回落到代码里的旧值——"改了配置却没生效"必须表现为
        启动失败，而不是变成一个看不出来的实验变量。
        """
        names = {item.name for item in fields(cls)}
        missing = sorted(names - set(data))
        unknown = sorted(set(data) - names)
        if missing:
            raise ValueError(f"缺少字段：{', '.join(missing)}")
        if unknown:
            raise ValueError(f"未知字段：{', '.join(unknown)}")

        values = dict(data)
        raw_tools = values["auto_approve_tools"]
        if not isinstance(raw_tools, (list, tuple)) or not all(isinstance(item, str) for item in raw_tools):
            raise ValueError("auto_approve_tools 必须是字符串数组")
        values["auto_approve_tools"] = tuple(raw_tools)

        for key in (
            "max_steps",
            "transient_per_step",
            "max_repairs",
            "max_plan_attempts",
            "tool_disclosure_threshold",
            "tool_disclosure_max",
            "tool_disclosure_summary_chars",
            "max_epochs",
            "job_context_chars",
            "job_rollup_after_epochs",
            "conversation_recent_turns",
            "conversation_compact_after_turns",
            "conversation_compact_chars",
            "conversation_memory_chars",
            "max_clarify_rounds",
            "evidence_max_steps",
            "evidence_clip_chars",
            "delivery_max_steps",
            "delivery_observation_chars",
            "delivery_observations_chars",
            "observation_data_value_chars",
            "observation_data_total_chars",
            "observation_data_max_nodes",
            "skills_prompt_chars",
            "http_body_max_chars",
        ):
            value = values[key]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key} 必须是整数")
        if values["tool_disclosure_threshold"] < 0:
            raise ValueError("tool_disclosure_threshold 必须 >= 0")
        if values["tool_disclosure_max"] < 1:
            raise ValueError("tool_disclosure_max 必须 >= 1")
        if values["tool_disclosure_summary_chars"] < 1:
            raise ValueError("tool_disclosure_summary_chars 必须 >= 1")
        if values["max_epochs"] < 1:
            raise ValueError("max_epochs 必须 >= 1")
        if values["job_context_chars"] < 1000:
            raise ValueError("job_context_chars 必须 >= 1000")
        if values["job_rollup_after_epochs"] < 1:
            raise ValueError("job_rollup_after_epochs 必须 >= 1")
        if values["conversation_recent_turns"] < 1:
            raise ValueError("conversation_recent_turns 必须 >= 1")
        if values["conversation_compact_after_turns"] < 1:
            raise ValueError("conversation_compact_after_turns 必须 >= 1")
        if values["conversation_compact_chars"] < 100:
            raise ValueError("conversation_compact_chars 必须 >= 100")
        if values["conversation_memory_chars"] < 1000:
            raise ValueError("conversation_memory_chars 必须 >= 1000")
        wall = values["max_wall_s"]
        if isinstance(wall, bool) or not isinstance(wall, (int, float)):
            raise ValueError("max_wall_s 必须是数字")
        values["max_wall_s"] = float(wall)
        return cls(**values)


# --------------------------------------------------------------------------- #
# 高危目标保护（D-054）：fs.delete 的硬保护清单
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ProtectRule:
    """一条高危目标保护规则：workspace 相对 POSIX 路径模式（目录 = 子树全保）。

    ``pattern`` 按「解析后的相对路径 == pattern 或在其前缀下」匹配；
    Windows 上大小写折叠后比对（堵 ``.GIT`` 这类拼写绕过）。
    命中即 ``protected_target``：确定性策略拒绝，人工审批不能覆盖。
    """

    pattern: str
    reason: str


#: registry / 审计钩子在调用方没给规则时的缺省保护清单——与出厂的
#: ``jagent/config/protect.toml`` 同源（那份文件才是 I6 旋钮，可由用户增改）。
DEFAULT_PROTECT_RULES: tuple[ProtectRule, ...] = (
    ProtectRule(pattern=".git", reason="版本库元数据，删除会破坏仓库完整性"),
    ProtectRule(pattern=".env", reason="密钥与环境配置"),
    ProtectRule(pattern=".sandbox/home", reason="沙箱自身基建（子进程 HOME 收口目录）"),
)


# --------------------------------------------------------------------------- #
# MCP 服务清单（D-082）：config/mcp.toml 的配置形状
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class McpServerConfig:
    """一条 MCP 服务声明（``config/mcp.toml`` 的数据形状）。

    只装清单事实（名字 + 端点），不装凭证——API key 是部署状态，走
    ``JAGENT_MCP_API_KEY`` 环境变量；运行期持钥方是 ``adapters.mcp.McpServer``。
    """

    name: str
    url: str


# --------------------------------------------------------------------------- #
# 脱敏规则（M3 / PRD 铁律 10）：config/redact.toml 的配置形状
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PiiPattern:
    """一条 PII 识别模式：``name`` 供审计溯源（run 指纹可归因到具体规则），``regex`` 是识别本体。

    事件是 append-only（I1）——PII 一旦进观测就是真相源，事后无法撤回；
    所以这些模式必须在数据进真相**之前**由工具边界应用（M2），不是导出时补救。
    """

    name: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class RedactRules:
    """PII 保守白名单（用户裁决 D-086：手机号/邮箱/证件号 + 常见字段名起步）。

    全部是数据（I6），从 ``config/redact.toml`` 装载；空规则 = 显式关闭 PII
    识别，是正当部署形态。字段名规则做**精确匹配**（保守白名单语义，
    ``user_phone`` 这类变体不命中——宁可漏给披露字段兜底，不做模糊猜测）。
    """

    pii_patterns: tuple[PiiPattern, ...] = ()
    pii_fields: frozenset[str] = frozenset()
