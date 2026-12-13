"""JAgent v8 · contracts.

只放类型，不放行为。`agent/` 与 `harness/` 都只依赖这个文件，互相不认识。

设计约束（来自架构图的 16 个框 + Session）：
- 一个 run 的产物是 Result；一次对话的产物是 Delivery（事实块 + 解读）。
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
SCHEMA_VERSION = 3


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
    # turn 层
    TURN_RECEIVED = "turn.received"
    INTENT_ROUTED = "intent.routed"
    INTENT_CONFIRMED = "intent.confirmed"
    CLARIFY_ASKED = "clarify.asked"
    SLOT_UPDATED = "slot.updated"
    TURN_ENDED = "turn.ended"
    # 计划
    PLAN_PROPOSED = "plan.proposed"
    PLAN_REJECTED = "plan.rejected"
    PLAN_FROZEN = "plan.frozen"
    PLAN_AMENDED = "plan.amended"
    # 执行
    STEP_STATE_CHANGED = "step.state_changed"
    STEP_STARTED = "step.started"
    STEP_FINISHED = "step.finished"
    ARTIFACT_WRITTEN = "artifact.written"
    STEP_VERIFIED = "step.verified"
    #: 步骤通过时的整树指纹（缺口 3）：恢复对账用「结束之后世界变没变」
    # 代替「冻结之后变没变」，写文件的步骤不再被自己的写多失效一次（D-029）。
    STEP_FINGERPRINTED = "step.fingerprinted"
    FAILURE_CLASSIFIED = "failure.classified"
    BUDGET_CONSUMED = "budget.consumed"
    # 人工
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RECEIVED = "approval.received"
    APPROVAL_RESOLVED = "approval.resolved"
    RUN_SUSPENDED = "run.suspended"
    RUN_RESUMED = "run.resumed"
    STEP_INVALIDATED = "step.invalidated"
    #: 恢复时的环境指纹快照（G-05）：只记录「恢复前采了一次指纹、和冻结时比变了没」，
    #: 不在这里判定谁该重跑——判定属于 Runner，这条事件只是事实。
    ENV_FINGERPRINTED = "env.fingerprinted"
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
    REPORT_RENDERED = "report.rendered"
    ADVICE_DELIVERED = "advice.delivered"
    #: L2 外部记忆（D-030）：模型起草的条目待用户确认；确认/取消落 `memory.resolved`。
    MEMORY_PROPOSED = "memory.proposed"
    MEMORY_RESOLVED = "memory.resolved"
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


class ApprovalResolution(StrEnum):
    """一次审批解析的四种结果；只有 APPLIED 让 run 前进。"""

    APPLIED = "applied"
    DUPLICATE = "duplicate"
    EXPIRED = "expired"
    AMEND = "amend"


#: 每个事件必须具备的 payload 字段（多可以，少不行）。
REQUIRED_FIELDS: dict[EventType, tuple[str, ...]] = {
    EventType.TURN_RECEIVED: ("text_hash",),
    EventType.INTENT_ROUTED: ("type", "confidence", "missing_params"),
    EventType.INTENT_CONFIRMED: ("type",),
    EventType.CLARIFY_ASKED: ("round", "kind", "questions"),
    EventType.SLOT_UPDATED: ("name", "value", "source"),
    EventType.TURN_ENDED: ("outcome",),
    EventType.PLAN_PROPOSED: ("plan", "plan_hash", "attempt"),
    #: 首次草案用 `attempt`，replan 被拒用 `plan_version`（二选一，见 validate_draft）。
    EventType.PLAN_REJECTED: ("issues", "plan_hash"),
    EventType.PLAN_FROZEN: ("plan", "plan_hash", "version"),
    EventType.PLAN_AMENDED: ("plan", "plan_hash", "version", "reason", "invalidated"),
    EventType.STEP_STATE_CHANGED: ("step_id", "from", "to", "reason"),
    EventType.STEP_STARTED: ("step_id", "attempt", "idempotency_key"),
    EventType.STEP_FINISHED: ("step_id", "status", "artifact_refs"),
    EventType.ARTIFACT_WRITTEN: ("artifact_id", "sha256", "bytes"),
    EventType.STEP_VERIFIED: ("step_id", "result", "checks", "verification"),
    EventType.STEP_FINGERPRINTED: ("step_id", "fp_hash"),
    EventType.MEMORY_PROPOSED: ("entries",),
    EventType.MEMORY_RESOLVED: ("applied", "decision"),
    EventType.MODEL_CALLED: ("purpose", "tokens_in", "tokens_out", "duration_ms"),
    EventType.FAILURE_CLASSIFIED: ("step_id", "class", "error_code"),
    EventType.BUDGET_CONSUMED: ("kind", "delta", "total"),
    EventType.APPROVAL_REQUESTED: ("step_id", "token", "payload_hash", "expires_at"),
    EventType.APPROVAL_RECEIVED: ("token", "decision"),
    EventType.APPROVAL_RESOLVED: ("token", "applied"),
    EventType.RUN_SUSPENDED: ("at_step",),
    EventType.RUN_RESUMED: ("from_seq",),
    EventType.STEP_INVALIDATED: ("step_id", "reason"),
    EventType.ENV_FINGERPRINTED: ("fp_hash", "changed"),
    EventType.RUN_STARTED: ("run_id", "kind", "env"),
    EventType.RUN_COMPLETED: ("result",),
    EventType.RUN_FAILED: ("reason",),
    EventType.RUN_CANCELLED: ("reason",),
    EventType.CANCEL_REQUESTED: ("reason",),
    EventType.RUN_TRANSITION_REJECTED: ("from", "to", "reason", "illegal"),
    EventType.REPORT_RENDERED: ("result",),
    EventType.ADVICE_DELIVERED: ("advice", "mode", "delivery"),
    # ── PES（D-PES-001..015）。
    EventType.CONTEXT_CREATED: ("request_id", "stage_versions"),
    EventType.STAGE_STARTED: ("stage", "stage_version"),
    EventType.STAGE_FINISHED: ("stage", "stage_version", "duration_ms", "ok"),
    EventType.PLAN_DEGRADED: ("reason",),
    EventType.PLAN_REVISED: ("plan", "plan_hash", "version", "kind", "invalidated"),
    EventType.COMMITMENT_DECIDED: ("step_id", "decision", "damage", "threshold", "plan_version"),
    EventType.SUMMARY_RENDERED: ("generated_by", "sourced_count", "inferred_count"),
    EventType.WRITEBACK_COMMITTED: ("target", "payload_digest"),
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


def payload_run_ref(event: Event | EventDraft) -> str | None:
    """交付事件的只读 run 引用（不是 run 身份，不参与守卫/折叠）。

    交付发生在 run 终态之后，不能带 ``run_id``（I1 会把终态 run 上的任何事件拒绝）；
    ``advice.delivered`` 用 ``run_ref`` 让审计/时间线能按 run 找到最终交付。
    """
    value = event.payload.get("run_ref")
    return value if isinstance(value, str) and value else None


def event_parts(event: "Event | EventDraft | dict[str, Any]") -> tuple[str, dict[str, Any]]:
    """投影的统一事件读取口（能修一处不修两处）：Event 对象 / EventDraft /
    等价 dict → ``(type 文本, payload)``。测试夹具常用 dict 流，投影层不应
    各写一套判型。"""
    if isinstance(event, dict):
        return str(event.get("type", "")), dict(event.get("payload") or {})
    event_type = getattr(event, "type", None)
    return str(getattr(event_type, "value", event_type) or ""), dict(getattr(event, "payload", None) or {})


def is_turn_chain_boundary(event: Event) -> bool:
    """追问（needs_input）不是对话链边界：之前的槽位仍属同一条澄清链。"""

    return event.type is EventType.TURN_ENDED and event.payload.get("outcome") != "needs_input"


def is_clarify_budget_cycle_end(event: Event) -> bool:
    """只有真正交付的 turn 才结束 clarify 的计数周期（D-064）。"""

    return event.type is EventType.TURN_ENDED and event.payload.get("outcome") in ("answered", "handed_off")


def _is_positive_int(value: object) -> bool:
    """正整数的严格判定（bool 是 int 子类，不能混进来）。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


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


# --------------------------------------------------------------------------- #
# 意图与槽位
# --------------------------------------------------------------------------- #


class IntentType(StrEnum):
    ADVISE = "advise"  # 模糊：价值判断，无 ground truth
    EXECUTE = "execute"  # 确定：有可机器验证的完成态
    #: 需要外部事实 + 结论是价值判断：先取数（只读计划），再基于证据给建议。
    GATHER = "gather"


@dataclass(frozen=True)
class IntentDecision:
    type: IntentType
    confidence: float
    missing_params: tuple[str, ...] = ()
    single_step: bool = False
    target_tool: str | None = None
    reason: str = ""

    @property
    def needs_path_choice(self) -> bool:
        return self.confidence < 0.7


@dataclass(frozen=True)
class Slot:
    name: str
    value: Any
    source: str = "user"  # user | inferred
    asked_round: int = 0


@dataclass(frozen=True)
class Question:
    slot: str
    text: str
    options: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# 计划与断言
# --------------------------------------------------------------------------- #


class OnFail(StrEnum):
    RETRY = "retry"  # 瞬时：执行器内重试
    REPAIR = "repair"  # 断言：改参数/改计划
    ASK_USER = "ask_user"  # 确定性：升级人工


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


def postcondition_observations(spec: ToolSpec) -> set[str]:
    """后置条件实际会读的观测名；机械守卫与两处检查共用同一映射。"""

    names: set[str] = set()
    for item in spec.postconditions:
        if item.id == "observation_present":
            name = item.params.get("name")
            if isinstance(name, str):
                names.add(name)
        elif item.id == "exit_code_zero":
            names.add("exit_code")
    return names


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
    on_fail: OnFail = OnFail.REPAIR
    gated: bool = False
    required: bool = True
    env_probes: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceReq:
    """取数前声明的证据要求：某一步的某个观测名必须齐。"""

    step_id: str
    field: str


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    version: int = 1
    #: 取数完成后要不要基于证据给建议（planner 显式声明，不靠路由猜）。
    #: 目前只允许 "advice" 或 None。
    then: str | None = None
    #: 取数前声明的证据清单；是否满足只由 jagent/evidence.py 的 missing() 计算。
    evidence_requires: tuple[EvidenceReq, ...] = ()

    def hash(self) -> str:
        # 注意：必须走 step_to_dict，不能用 s.__dict__——Verify 是 dataclass，
        # digest_of 只接受 JSON 可编码的值。
        return digest_of(
            {
                "steps": [step_to_dict(s) for s in self.steps],
                "version": self.version,
                "then": self.then,
                "evidence_requires": [evidence_req_to_dict(r) for r in self.evidence_requires],
            }
        )

    def by_id(self) -> dict[str, Step]:
        return {s.id: s for s in self.steps}

    def order(self) -> list[Step]:
        """拓扑序；有环直接抛。"""
        by_id = self.by_id()
        seen: set[str] = set()
        out: list[Step] = []

        def visit(step: Step, stack: tuple[str, ...]) -> None:
            if step.id in seen:
                return
            if step.id in stack:
                raise ValueError(f"cycle in plan: {' -> '.join((*stack, step.id))}")
            for dep in step.depends_on:
                if dep not in by_id:
                    raise ValueError(f"step {step.id} depends on unknown step {dep}")
                visit(by_id[dep], (*stack, step.id))
            seen.add(step.id)
            out.append(step)

        for step in self.steps:
            visit(step, ())
        return out

    def downstream(self, step_id: str) -> list[str]:
        """包含自己 + 所有（传递）下游。增量重跑的失效范围。"""
        children: dict[str, list[str]] = {}
        for step in self.steps:
            for dep in step.depends_on:
                children.setdefault(dep, []).append(step.id)
        out: list[str] = []
        stack = [step_id]
        while stack:
            cur = stack.pop()
            if cur in out:
                continue
            out.append(cur)
            stack.extend(children.get(cur, []))
        return out


def evidence_req_to_dict(req: EvidenceReq) -> dict[str, Any]:
    return {"step_id": req.step_id, "field": req.field}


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
        "on_fail": step.on_fail.value,
        "gated": step.gated,
        "required": step.required,
        "env_probes": list(step.env_probes),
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
        on_fail=OnFail(data.get("on_fail", "repair")),
        gated=bool(data.get("gated", False)),
        required=bool(data.get("required", True)),
        env_probes=tuple(data.get("env_probes") or ()),
    )


def plan_to_dict(plan: Plan) -> dict[str, Any]:
    return {
        "steps": [step_to_dict(s) for s in plan.steps],
        "version": plan.version,
        "then": plan.then,
        "evidence_requires": [evidence_req_to_dict(r) for r in plan.evidence_requires],
    }


def plan_from_dict(data: dict[str, Any]) -> Plan:
    return Plan(
        steps=tuple(step_from_dict(s) for s in data["steps"]),
        version=int(data.get("version", 1)),
        then=data.get("then"),
        evidence_requires=tuple(
            EvidenceReq(step_id=r["step_id"], field=r["field"]) for r in data.get("evidence_requires") or ()
        ),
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

    def descriptor(self) -> dict[str, Any]:
        """喂给 Planner 的最小描述（合同是数据，新工具只加数据）。"""
        return {
            "name": self.name,
            "args": self.args_schema,
            "side_effect": self.side_effect.value,
            "readonly": self.readonly,
            "error_codes": list(self.error_codes),
            "observations": list(self.observations),
            "observation_provenance": {name: kind.value for name, kind in self.observation_provenance.items()},
            "postconditions": [{"id": item.id, "params": dict(item.params)} for item in self.postconditions],
            "read_back": (
                None
                if self.read_back is None
                else {
                    "kind": self.read_back.kind.value,
                    "path_arg": self.read_back.path_arg,
                    "expected_arg": self.read_back.expected_arg,
                }
            ),
            "opaque": self.opaque,
            "description": self.description,
        }


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str = ""
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""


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
# 建议 / 合规 / 结果
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Citation:
    """建议里对某条观测的引用。

    ``seq`` **由系统回填**（Session 按 ``(step_id, field)`` 从 ``step.finished`` 或
    artifact 查），模型输出的 schema 里不出现此字段——模型看不到事件序号，给了就能伪造。
    """

    step_id: str  # 必须是本次 run 的已通过步骤
    field: str  # 观测名，例如 "data.pe" / "stdout"
    label: str = ""  # 给人看的来源名
    seq: int | None = None


@dataclass(frozen=True)
class Advice:
    info: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    framework: tuple[str, ...] = ()
    #: 对账用；有 refs 时展示层用 refs 渲染【信息来源】，忽略 sources。
    refs: tuple[Citation, ...] = ()
    sources: tuple[str, ...] = ()
    disclaimer: str = ""
    body: str = ""


@dataclass(frozen=True)
class EvidenceItem:
    """一次 run 里某一步产出的证据（观测值已截断）。"""

    step_id: str
    seq: int
    status: str
    observations: dict[str, str]
    truncated: tuple[str, ...]
    artifact_ids: tuple[str, ...]


@dataclass(frozen=True)
class EvidenceBundle:
    """gather / execute 收尾时交给 Propose 的证据包；内部对象，不落事件。"""

    run_id: str
    items: tuple[EvidenceItem, ...]
    omitted_steps: int = 0


# --------------------------------------------------------------------------- #
# Planner 草稿（planner 除计划外的三种输出模式）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ClarifyDraft:
    """Planner 判定信息不足时的澄清草稿。

    问题由模型根据工具 args schema 现场生成，不来自静态槽位表；
    Session 只校验形状与合法性（slot 名、数量、长度），内容不校验。
    """

    questions: tuple[Question, ...]


@dataclass(frozen=True)
class ReplyDraft:
    """无需工具的直接回答（闲聊 / 常识问答）。

    正文只做旧槽位语法清洗；指令词表已删除（D-060 ④：报告解读仍保留一条绊网，
    闲聊直答不再扫描）。
    """

    text: str


@dataclass(frozen=True)
class AdviceDraft:
    """结论性建议草稿；正文直接作为解读投递（不再过闸门）。"""

    advice: Advice


#: PlannerPort 的返回值：计划或三种草稿之一。
@dataclass(frozen=True)
class MemoryEntry:
    """一条长期记忆（D-030 L2）：四类之一，内容一句话，来源在落盘时标注。

    ``category`` ∈ ``user / feedback / project / reference``——写入口收敛，
    不允许第四种自造类别。"""

    category: str
    content: str


@dataclass(frozen=True)
class MemoryDraft:
    """模型起草的长期记忆（planner mode ``"memory"``）。

    起草不是写入：Session 落 ``memory.proposed`` 并等用户确认，确认后才进
    ``memory.md``（M6-A：模型起草、人点头、写入落事件留痕）。"""

    entries: tuple[MemoryEntry, ...] = ()


PlannerDraft = Plan | ClarifyDraft | ReplyDraft | AdviceDraft | MemoryDraft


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


class StepStatus(StrEnum):
    """step 的状态机取值（值与事件 payload 中的字符串逐字相同）。"""

    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    STALE = "stale"
    SKIPPED = "skipped"


class RunVerdict(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class StepReport:
    id: str
    status: str
    #: D-062：contract / execution_only / not_applicable。只描述验证等级，不描述语义正确。
    verification: str = VerificationKind.NOT_APPLICABLE.value
    postcondition: str = ""
    artifact_refs: tuple[str, ...] = ()
    checks: tuple[dict[str, Any], ...] = ()
    evidence_seqs: tuple[int, ...] = ()


@dataclass(frozen=True)
class Result:
    run_id: str
    verdict: RunVerdict
    steps: tuple[StepReport, ...] = ()
    summary: str = ""
    remaining_plan: tuple[str, ...] = ()
    budget_used: dict[str, float] = field(default_factory=dict)
    generated_by: str = "template"
    #: 有合同证据的步骤数（D-062；不是"语义已验证"）。
    verified_steps: int = 0
    #: 仅确认执行成功的步骤数（D-062）。
    execution_only_steps: int = 0


def is_legal_transition(payload: dict[str, Any]) -> bool:
    """`illegal=True` 的状态转移是「被拒的事实」，不得被投影当成真实终态（RVW-33/34）。"""

    return not bool(payload.get("illegal"))


def result_from_dict(data: dict[str, Any]) -> Result:
    """事件 payload（JSON dict）→ 内存强类型 ``Result``；未知字段忽略。"""

    steps = tuple(
        StepReport(
            id=str(step.get("id") or ""),
            status=str(step.get("status") or ""),
            verification=str(step.get("verification") or VerificationKind.NOT_APPLICABLE.value),
            postcondition=str(step.get("postcondition") or ""),
            artifact_refs=tuple(step.get("artifact_refs") or ()),
            checks=tuple(step.get("checks") or ()),
            evidence_seqs=tuple(step.get("evidence_seqs") or ()),
        )
        for step in (data.get("steps") or ())
    )
    return Result(
        run_id=str(data.get("run_id") or ""),
        verdict=RunVerdict(data.get("verdict") or RunVerdict.COMPLETED.value),
        steps=steps,
        summary=str(data.get("summary") or ""),
        remaining_plan=tuple(data.get("remaining_plan") or ()),
        budget_used=dict(data.get("budget_used") or {}),
        generated_by=str(data.get("generated_by") or ""),
        verified_steps=int(data.get("verified_steps") or 0),
        execution_only_steps=int(data.get("execution_only_steps") or 0),
    )


@dataclass(frozen=True)
class Delivery:
    """一次对外回答：事实块 + 解读。两者都由 ``app.answer.compose_answer`` 组装。"""

    text: str
    #: 代码写的事实块。
    facts: str = ""
    #: 模型写的解读（可为空）。
    interpretation: str = ""
    #: 只表达"模型没给出话"这一类降级。
    fallback: dict[str, Any] = field(default_factory=dict)
    artifact_id: str | None = None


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
    observation_data_value_chars: int = 2000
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
    def from_mapping(cls, data: dict[str, Any]) -> Budget:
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
        wall = values["max_wall_s"]
        if isinstance(wall, bool) or not isinstance(wall, (int, float)):
            raise ValueError("max_wall_s 必须是数字")
        values["max_wall_s"] = float(wall)
        return cls(**values)

    def as_dict(self) -> dict[str, float]:
        return {
            "max_steps": float(self.max_steps),
            "max_wall_s": self.max_wall_s,
            "transient_per_step": float(self.transient_per_step),
            "max_repairs": float(self.max_repairs),
            "max_plan_attempts": float(self.max_plan_attempts),
        }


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
