"""JAgent · 标准库与求值投影（M5，W3，D-088 裁决落定）。

标准 = 用户确认过的判定标准（"订单终态 = 已支付"）——产品的核心资产
（PRD S6/F5/F7）。本模块是标准的唯一事实源与求值的唯一实现：

* **存储**：``<数据根>/standards/<standard_id>.json``（用户数据，memory.md
  同信任层级——权威存储在数据根**不在事件库**，签发留痕同此裁决）；
  total 扫描（坏档案进 invalid 明细可见不抛穿，environments/skills 同纪律）；
* **求值**：``evaluate_run`` 纯派生投影（事件流只读、零写、零模型）——
  run 完成后代码求值每条 active 标准 → 命中 / 未命中 / 判不了。
  **标准命中是评估事实不是验证事实**：D-062 一字不动，UI 不借
  "已验证/verified" 措辞；
* **差异**：``compare_reports`` 只列差异不判原因（PRD F7 简版）——
  通过 / 新失败 / 标准失效三态。

三类 MVP 谓词（封闭清单，fail-closed：未知谓词拒入库、求值兜底判不了）：
``status_eq``（步的 HTTP 状态码 == 期望）、``field_eq``（响应 JSON 体字段
== 期望，路径 ``body_json.a.b.c``）、``observation_present``（某观测在场）。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .contracts import event_parts

STANDARDS_SCHEMA_VERSION = 1

#: 标准名的唯一合法形状（防路径逃逸；environments/skills 同纪律）。
STANDARD_ID_RE = re.compile(r"^[a-z0-9_-]+$")

#: 求值谓词封闭清单（fail-closed：清单外的一律拒绝入库）。
PREDICATES: tuple[str, ...] = ("status_eq", "field_eq", "field_present", "observation_present")

_STATUSES = ("active", "disabled", "deleted")
#: 绑接口的写法：METHOD + 空格 + 路径（如 "GET /api/v1/products"）。
_OPERATION_RE = re.compile(r"^[A-Z]+ /\S*$")
_EXPECTED_KEYS = frozenset(
    {
        "schema_version",
        "standard_id",
        "env_id",
        "scene",
        "business",
        "assertion",
        "source_run_id",
        "note",
        "status",
        "path",
        "version",
    }
)
_VERDICTS_FILE = "_verdicts.json"

#: 签发决定白名单（PRD S5：逐条 [签发]/[驳回并写原因]）。
VERDICT_DECISIONS: tuple[str, ...] = ("signed", "rejected")


class StandardError(RuntimeError):
    """标准档案管理失败（管理面操作，消息给人读）。"""


@dataclass(frozen=True)
class StandardAssertion:
    """声明式断言（结构化数据，不是自由表达式——D-062 边界）。

    ``step_id`` 精确引用来源 run 里的步；``field`` 对 field_eq 是响应 JSON
    体字段路径（``body_json.a.b.c``）、对 observation_present 是观测名。
    """

    predicate: str
    step_id: str = ""
    field: str = ""
    expected: Any = None
    #: 绑接口（"GET /api/v1/products"）；与 step_id 二选一。
    #: 绑接口的标准才能套到任何同接口的步骤上（C1）。
    operation: str = ""


@dataclass(frozen=True)
class StandardRecord:
    """一份标准。双面结构：business 给人确认，assertion 给代码求值（PRD §8）。"""

    standard_id: str
    env_id: str
    scene: str
    business: str
    assertion: StandardAssertion
    source_run_id: str
    note: str = ""
    status: str = "active"
    #: 可选关联路径（M5/W5 裁决 A）：知识档案章节按它自动引用本标准。
    path: str = ""
    #: 标准版本：变更即递增。结论要能归因到"哪一版标准"（C1）。
    version: int = 1
    schema_version: int = STANDARDS_SCHEMA_VERSION

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "standard_id": self.standard_id,
            "env_id": self.env_id,
            "scene": self.scene,
            "business": self.business,
            "assertion": {
                "predicate": self.assertion.predicate,
                "step_id": self.assertion.step_id,
                "field": self.assertion.field,
                "expected": self.assertion.expected,
                "operation": self.assertion.operation,
            },
            "source_run_id": self.source_run_id,
            "note": self.note,
            "status": self.status,
            "path": self.path,
            "version": self.version,
        }


@dataclass(frozen=True)
class InvalidStandard:
    """一个无效档案及原因：不参与求值，但必须可见（API 展示）。"""

    standard_id: str
    reason: str


@dataclass(frozen=True)
class StandardsScan:
    valid: tuple[StandardRecord, ...]
    invalid: tuple[InvalidStandard, ...]


@dataclass(frozen=True)
class StandardVerdict:
    """一条标准对一次 run 的求值结果。verdict ∈ hit / miss / undecidable。

    ``undecidable`` = 系统判不了的项 → 结论页"待用户签发"清单的候选
    （PRD §8 第五层：谁提出 = 系统，谁求值 = 用户）。
    """

    standard_id: str
    scene: str
    business: str
    verdict: str
    detail: str


@dataclass(frozen=True)
class StandardsReport:
    run_id: str
    verdicts: tuple[StandardVerdict, ...]


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #


def _validate(record: StandardRecord) -> list[str]:
    return [
        *_validate_identity(record),
        *_validate_assertion(record.assertion),
    ]


def _validate_identity(record: StandardRecord) -> list[str]:
    """档案身份与元数据字段（ID/场景/来源/状态/版本）。"""
    reasons: list[str] = []
    if not STANDARD_ID_RE.match(record.standard_id):
        reasons.append(f"standard_id 不合规（限小写字母/数字/下划线/连字符）：{record.standard_id!r}")
    if record.standard_id.startswith("_"):
        reasons.append("standard_id 不能以下划线开头（保留名空间：_verdicts）")
    if not record.scene.strip():
        reasons.append("scene 缺非空场景名")
    if not record.business.strip():
        reasons.append("business 缺非空业务表达")
    if not record.env_id.strip():
        reasons.append("env_id 缺非空（组织字段；求值暂不按环境过滤，见规格已知边界）")
    if not record.source_run_id.strip():
        reasons.append("source_run_id 缺非空（PRD S6：全部有来源记录）")
    if record.status not in _STATUSES:
        reasons.append(f"status 只允许 {'/'.join(_STATUSES)}：{record.status!r}")
    if record.schema_version != STANDARDS_SCHEMA_VERSION:
        reasons.append(f"schema_version 只允许 {STANDARDS_SCHEMA_VERSION}")
    if isinstance(record.version, bool) or not isinstance(record.version, int) or record.version < 1:
        reasons.append(f"version 必须是 >=1 的整数：{record.version!r}")
    return reasons


def _validate_assertion(assertion: StandardAssertion) -> list[str]:
    """断言合法性：谓词白名单 + 绑定目标 + 各谓词的必填面（fail-closed）。"""
    reasons: list[str] = []
    if assertion.predicate not in PREDICATES:
        reasons.append(f"predicate 只允许 {'/'.join(PREDICATES)}：{assertion.predicate!r}")
    has_operation = bool(assertion.operation.strip())
    has_step = bool(assertion.step_id.strip())
    # 绑接口才能跨运行复用；旧格式（step_id）保留，但两者必须且只能有一个。
    if has_operation == has_step:
        reasons.append("assertion 必须且只能绑定 operation（接口）或 step_id（旧格式）之一")
    if has_operation and not _OPERATION_RE.match(assertion.operation.strip()):
        reasons.append(f"operation 必须形如 'GET /api/v1/products'：{assertion.operation!r}")
    if assertion.predicate in ("field_eq", "field_present", "observation_present") and not assertion.field.strip():
        reasons.append(f"predicate={assertion.predicate} 需要非空 field")
    if assertion.predicate in ("status_eq", "field_eq") and assertion.expected is None:
        reasons.append(f"predicate={assertion.predicate} 需要非空 expected")
    try:
        json.dumps(assertion.expected)
    except (TypeError, ValueError):
        reasons.append("expected 必须可 JSON 序列化（档案是 JSON 文件）")
    return reasons


# --------------------------------------------------------------------------- #
# 存储（total 扫描，environments 同款纪律）
# --------------------------------------------------------------------------- #


def save_standard(root: str | Path, record: StandardRecord) -> None:
    """保存（upsert）一份标准；非法即拒，磁盘不留半份文件。"""
    reasons = _validate(record)
    if reasons:
        raise StandardError(f"标准档案不合法：{'；'.join(reasons)}")
    directory = Path(root) / "standards"
    directory.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record.to_json(), ensure_ascii=False, indent=2) + "\n"
    (directory / f"{record.standard_id}.json").write_text(text, encoding="utf-8")


def load_standards(root: str | Path) -> StandardsScan:
    """扫描标准根：total 解析，坏档案进 invalid 明细不抛穿；缺目录 = 合法零态。"""
    directory = Path(root) / "standards"
    if not directory.is_dir():
        return StandardsScan((), ())
    valid: list[StandardRecord] = []
    invalid: list[InvalidStandard] = []
    for entry in sorted(directory.iterdir(), key=lambda item: item.name):
        if not entry.is_file() or entry.name.startswith("_"):
            continue
        standard_id = entry.stem
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            invalid.append(InvalidStandard(standard_id=standard_id, reason="文件不是可读的 JSON 对象"))
            continue
        record, reason = _standard_from_json(data, standard_id)
        if record is None or reason is not None:
            invalid.append(InvalidStandard(standard_id=standard_id, reason=reason or "档案校验未通过"))
            continue
        valid.append(record)
    return StandardsScan(tuple(valid), tuple(invalid))


def delete_standard(root: str | Path, standard_id: str) -> None:
    """软删：status=deleted，档案保留（历史可查）；不存在的 id 报错。"""
    scan = load_standards(root)
    record = next((item for item in scan.valid if item.standard_id == standard_id), None)
    if record is None:
        raise StandardError(f"没有找到标准 {standard_id!r}。")
    save_standard(root, _replace_status(record, "deleted"))


def _replace_status(record: StandardRecord, status: str) -> StandardRecord:
    return replace(record, status=status)


def load_signed_verdicts(root: str | Path) -> list[dict[str, Any]]:
    """读签发账本（数据根文件，D-088 裁决）：缺文件 = 合法零态；损坏 fail-closed。

    不静默清空——账本是对外展示的签发历史，损坏时继续追加或返回空列表都会
    制造"没有签发过"的假象（I1 纪律在管理面的同款延伸）。
    """
    path = Path(root) / "standards" / _VERDICTS_FILE
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StandardError(f"签发账本已损坏，拒绝读写：{path.name}（{type(exc).__name__}）。") from exc
    if not isinstance(data, list):
        raise StandardError(f"签发账本格式非法（不是列表），拒绝读写：{path.name}。")
    return data


def _validate_verdict_entries(entries: list[dict[str, Any]]) -> None:
    """签发条目形状校验：决定值白名单 + 逐条标准 id / 原因，fail-closed。"""
    reasons: list[str] = []
    if not isinstance(entries, list) or not entries:
        reasons.append("签发条目不能为空。")
    else:
        for index, entry in enumerate(entries):
            label = f"第 {index + 1} 条"
            if not isinstance(entry, dict):
                reasons.append(f"{label}不是对象。")
                continue
            standard_id = entry.get("standard_id")
            if not isinstance(standard_id, str) or not standard_id.strip():
                reasons.append(f"{label}缺 standard_id。")
            decision = entry.get("decision")
            if decision not in VERDICT_DECISIONS:
                reasons.append(f"{label}决定值 {decision!r} 非法（只允许 signed/rejected）。")
            reason = entry.get("reason", "")
            if not isinstance(reason, str):
                reasons.append(f"{label}原因必须是文本。")
    if reasons:
        raise StandardError("；".join(reasons))


def record_signed_verdicts(root: str | Path, run_id: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """签发留痕（D-088 裁决：数据根文件，memory.md 先例）——append-only 列表。

    ``entries`` 形如 ``[{"standard_id": ..., "decision": "signed|rejected",
    "reason": ...}]``。签名是对测试结论的正式决定，逐条带原因（PRD S5）。
    损坏账本拒绝追加，非法决定值拒绝落盘。
    """
    _validate_verdict_entries(entries)
    data = load_signed_verdicts(root)
    data.append(
        {
            "run_id": run_id,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "entries": entries,
        }
    )
    path = Path(root) / "standards" / _VERDICTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


# --------------------------------------------------------------------------- #
# 求值投影（纯派生：事件流只读、零写、零模型、幂等）
# --------------------------------------------------------------------------- #


def evaluate_run(root: str | Path, events: Any, run_id: str) -> StandardsReport:
    """对一次 run 求值全部 active 标准（停用的退出评估）。

    ``events`` 接受 ``store.read(run_id=...)`` 的结果（Event 对象流）或等价的
    dict 流（测试）；只消费 ``step.finished`` 且 status=ok 的观测——步没跑成，
    引用它的标准如实判"判不了"，不假装评估。
    """
    observations_by_step: dict[str, dict[str, Any]] = {}
    observations_by_operation: dict[str, dict[str, Any]] = {}
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished" or payload.get("status") != "ok":
            continue
        step_id = payload.get("step_id")
        observations = dict(payload.get("observations") or {})
        if isinstance(step_id, str):
            observations_by_step[step_id] = observations
        method = str(observations.get("method") or "").upper()
        path = str(observations.get("path") or "")
        if method and path:
            observations_by_operation[f"{method} {path}"] = observations
    verdicts = tuple(
        _evaluate_one(
            record,
            observations_by_operation.get(record.assertion.operation.strip())
            if record.assertion.operation.strip()
            else observations_by_step.get(record.assertion.step_id),
        )
        for record in load_standards(root).valid
        if record.status == "active"
    )
    return StandardsReport(run_id=run_id, verdicts=verdicts)


def compare_reports(current: StandardsReport, previous: StandardsReport) -> dict[str, list[str]]:
    """重跑差异（F7 简版）：只列差异，不判断原因（归因属后续版本）。

    三态：``passed``（两次都命中）/ ``new_failures``（上次命中这次未命中）/
    ``invalidated``（上次命中这次判不了——步没跑成或字段取不到）。
    """
    previous_verdicts = {verdict.standard_id: verdict.verdict for verdict in previous.verdicts}
    passed: list[str] = []
    new_failures: list[str] = []
    invalidated: list[str] = []
    for verdict in current.verdicts:
        was = previous_verdicts.get(verdict.standard_id)
        if was != "hit":
            continue
        if verdict.verdict == "hit":
            passed.append(verdict.standard_id)
        elif verdict.verdict == "miss":
            new_failures.append(verdict.standard_id)
        else:
            invalidated.append(verdict.standard_id)
    return {"passed": passed, "new_failures": new_failures, "invalidated": invalidated}


# --------------------------------------------------------------------------- #
# 内部
# --------------------------------------------------------------------------- #


def _evaluate_one(record: StandardRecord, observations: dict[str, Any] | None) -> StandardVerdict:
    assertion = record.assertion
    if observations is None:
        binding = assertion.operation or f"步 {assertion.step_id}"
        return StandardVerdict(
            record.standard_id,
            record.scene,
            record.business,
            "undecidable",
            f"{binding} 没有成功观测（未执行或失败），判不了。",
        )
    if assertion.predicate == "status_eq":
        actual = observations.get("status")
        detail = f"期望 {assertion.expected}，实际 {actual}"
        return StandardVerdict(
            record.standard_id,
            record.scene,
            record.business,
            "hit" if actual == assertion.expected else "miss",
            detail,
        )
    if assertion.predicate == "observation_present":
        present = assertion.field in observations and observations.get(assertion.field) is not None
        return StandardVerdict(
            record.standard_id,
            record.scene,
            record.business,
            "hit" if present else "miss",
            f"观测 {assertion.field} {'在场' if present else '不在场'}",
        )
    if assertion.predicate == "field_present":
        actual = _lookup_field(observations, assertion.field)
        present = actual is not _MISSING and actual is not None
        return StandardVerdict(
            record.standard_id,
            record.scene,
            record.business,
            "hit" if present else "miss",
            f"字段 {assertion.field} {'在场' if present else '不在场'}",
        )
    if assertion.predicate == "field_eq":
        actual = _lookup_field(observations, assertion.field)
        if actual is _MISSING:
            return StandardVerdict(
                record.standard_id,
                record.scene,
                record.business,
                "undecidable",
                f"字段 {assertion.field} 取不到（body 不是 JSON 或路径不存在），判不了。",
            )
        detail = f"期望 {assertion.expected!r}，实际 {actual!r}"
        return StandardVerdict(
            record.standard_id,
            record.scene,
            record.business,
            "hit" if actual == assertion.expected else "miss",
            detail,
        )
    return StandardVerdict(
        record.standard_id,
        record.scene,
        record.business,
        "undecidable",
        f"未知谓词 {assertion.predicate}（保存层已挡，这里兜底 fail-closed）。",
    )


_MISSING = object()


def _lookup_field(observations: dict[str, Any], path: str) -> Any:
    """``body_json.a.b.c`` = 解析 observations["body"] 后逐段下钻；其余路径直接走观测。"""
    parts = path.split(".")
    if parts and parts[0] == "body_json":
        raw = observations.get("body")
        if not isinstance(raw, str):
            return _MISSING
        try:
            current: Any = json.loads(raw)
        except ValueError:
            return _MISSING
        rest = parts[1:]
    else:
        current = observations
        rest = parts
    for part in rest:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return _MISSING
    return current


def _standard_from_json(data: Any, standard_id: str) -> tuple[StandardRecord | None, str | None]:
    """JSON → 标准；任何结构问题返回 (None, 原因)，不抛穿。"""
    if not isinstance(data, dict):
        return None, "档案必须是 JSON 对象"
    unknown = sorted(set(data) - _EXPECTED_KEYS)
    if unknown:
        return None, f"未知字段：{unknown}"
    if data.get("schema_version") != STANDARDS_SCHEMA_VERSION:
        return None, f"schema_version 非法：{data.get('schema_version')!r}"
    if data.get("standard_id") != standard_id:
        return None, "档案名与 standard_id 不一致（文件名是唯一权威）"
    for key in ("env_id", "scene", "business", "source_run_id", "note", "status"):
        if not isinstance(data.get(key), str):
            return None, f"{key} 必须是字符串"
    assertion = data.get("assertion")
    if not isinstance(assertion, dict):
        return None, "assertion 必须是表"
    for key in ("predicate", "step_id", "field"):
        if not isinstance(assertion.get(key), str):
            return None, f"assertion.{key} 必须是字符串"
    if not isinstance(assertion.get("operation", ""), str):
        return None, "assertion.operation 必须是字符串"
    record = StandardRecord(
        standard_id=standard_id,
        env_id=data["env_id"],
        scene=data["scene"],
        business=data["business"],
        assertion=StandardAssertion(
            predicate=assertion["predicate"],
            step_id=assertion["step_id"],
            field=assertion["field"],
            expected=assertion.get("expected"),
            operation=assertion.get("operation", ""),
        ),
        source_run_id=data["source_run_id"],
        note=data["note"],
        status=data["status"],
        path=str(data.get("path") or ""),
        version=int(data.get("version") or 1),
    )
    reasons = _validate(record)
    if reasons:
        return None, "；".join(reasons)
    return record, None
