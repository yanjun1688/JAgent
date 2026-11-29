"""JAgent · 导出投影（M6，W4）：一页结论 + 五段式证据包——"给开发能复现的材料"。

纯派生投影（PRD 效果②收口）：事件流 + 环境档案只读、零写、零模型、幂等。

* **一页结论**：总评 + 关注项（失败三件套简版）+ 覆盖说明——给汇报的汇总工件。
* **证据包五段式**：目标与环境 / 结论与依据 / 逐步执行记录 / 覆盖说明 / 复现指引
  （PRD S7）。逐步记录带**冻结 args** 与产物引用（可回查，铁律 4）。
* **脱敏（铁律 10）**：观测在工具边界已脱敏（M2/W1）；环境档案走脱敏视图；
  成文后对全文再过一遍 PII 规则兜底（防御纵深，M3 唯一实现）。**凭据永不入导出物**。
* **覆盖说明（W4 执行面）**：计划声明 vs 实际执行，机械三分类——已执行 /
  因失败未执行 / 未执行。"未探索区域"（资产差集）随 W5 知识索引升级，此处如实标注。
* **依据分层**：机器核对（合同证据）/ 仅执行 / 标准命中——标准命中是**评估事实**，
  措辞不借"已验证"（M5 词汇纪律）。

与 M5 的联动：证据包"结论与依据"内嵌 `standards.evaluate_run` 的求值明细。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import Budget, event_parts
from .environments import load_environments
from .logsupport import redact_personal
from .standards import StandardsReport, evaluate_run

#: 证据包逐步记录里单步观测的截断长度（I6 旋钮：Budget.evidence_clip_chars）。
_DEFAULT_CLIP = 600


@dataclass(frozen=True)
class ExportBundle:
    run_id: str
    one_pager: str
    evidence_package: str


def build_export(
    root: str | Path,
    events: Any,
    run_id: str,
    redact_rules: Any,
    budget: Budget,
    env_id: str | None = None,
) -> ExportBundle:
    """从事件流构建导出物。``events`` = store.read(run_id=...)（Event 流或等价 dict 流）。

    ``env_id`` 提供且该环境已有知识档案时，覆盖说明升级为"未探索区域"
    （已知路径中本次未触及——M7 联动）；无档案保持执行面覆盖。
    """
    facts = _collect_facts(events)
    report = evaluate_run(root, events, run_id)
    unexplored = _unexplored_paths(root, env_id, events)
    one_pager = _one_pager(facts, report)
    package = _evidence_package(root, facts, report, budget, unexplored)
    # 防御纵深：工具边界已脱敏，成文后再过一遍 PII 规则（规则随 config 演进，
    # 历史观测按当时规则脱敏；导出按当前规则兜底——rebuild 即生效）。
    return ExportBundle(
        run_id=run_id,
        one_pager=redact_personal(one_pager, redact_rules),
        evidence_package=redact_personal(package, redact_rules),
    )


# --------------------------------------------------------------------------- #
# 事件采集（与 standards 同款双形态读取口）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _StepFacts:
    step_id: str
    tool: str
    args: dict[str, Any]
    gated: bool
    status: str  # ok | failed | "" （"" = 计划声明但未执行）
    observations: dict[str, Any]
    artifact_refs: tuple[str, ...]
    error_code: str
    error_message: str
    verification: str  # contract / execution_only / not_applicable / ""（未验证）


@dataclass(frozen=True)
class _RunFacts:
    run_id: str
    env_fingerprint: dict[str, str]
    verdict: str  # completed | failed | cancelled | running
    reason: str
    steps: tuple[_StepFacts, ...]
    declared_ids: tuple[str, ...]


#: 终态事件 → verdict 人话；除 completed 外都带 reason。
_TERMINAL_EVENTS = {"run.completed": "completed", "run.failed": "failed", "run.cancelled": "cancelled"}


def _record_verification(current: dict[str, str], payload: dict[str, Any]) -> dict[str, str]:
    """step.verified 的 step_id/verification 采集；非法形状跳过（投影不抛穿）。"""
    step_id = payload.get("step_id")
    if isinstance(step_id, str):
        return {**current, step_id: str(payload.get("verification", ""))}
    return current


def _collect_facts(events: Any) -> _RunFacts:
    """只认事件的权威形状（PLAN_FROZEN 的 plan / STEP_FINISHED / 终态 / RUN_STARTED）。"""
    env_fingerprint: dict[str, str] = {}
    plan_steps: list[dict[str, Any]] = []
    by_step: dict[str, dict[str, Any]] = {}
    verification: dict[str, str] = {}
    verdict = "running"
    reason = ""
    run_id = ""

    for event in events:
        event_type, payload = event_parts(event)
        if event_type == "run.started":
            run_id = str(payload.get("run_id", "") or run_id)
            env = payload.get("env")
            if isinstance(env, dict):
                env_fingerprint = {str(k): str(v) for k, v in env.items()}
        elif event_type in ("plan.frozen", "plan.amended"):
            plan = payload.get("plan")
            if isinstance(plan, dict) and isinstance(plan.get("steps"), list):
                plan_steps = list(plan["steps"])  # amended 覆盖 frozen（最新计划权威）
        elif event_type == "step.finished":
            step_id = payload.get("step_id")
            if isinstance(step_id, str):
                by_step[step_id] = dict(payload)
        elif event_type == "step.verified":
            verification = _record_verification(verification, payload)
        elif event_type in _TERMINAL_EVENTS:
            verdict = _TERMINAL_EVENTS[event_type]
            if event_type != "run.completed":
                reason = str(payload.get("reason", ""))

    declared_ids = tuple(str(step.get("id")) for step in plan_steps if step.get("id") is not None)
    steps: list[_StepFacts] = []
    for step in plan_steps:
        step_id = str(step.get("id", ""))
        finished = by_step.get(step_id, {})
        steps.append(
            _StepFacts(
                step_id=step_id,
                tool=str(step.get("tool", "")),
                args=dict(step.get("args") or {}),
                gated=bool(step.get("gated")),
                status=str(finished.get("status", "")) if finished else "",
                observations=dict(finished.get("observations") or {}),
                artifact_refs=tuple(finished.get("artifact_refs") or ()),
                error_code=str(finished.get("error_code") or ""),
                error_message=str(finished.get("error_message") or ""),
                verification=verification.get(step_id, ""),
            )
        )
    return _RunFacts(
        run_id=run_id,
        env_fingerprint=env_fingerprint,
        verdict=verdict,
        reason=reason,
        steps=tuple(steps),
        declared_ids=declared_ids,
    )


# --------------------------------------------------------------------------- #
# 覆盖三分类（机械可算）
# --------------------------------------------------------------------------- #


def _coverage(facts: _RunFacts) -> tuple[list[_StepFacts], list[_StepFacts], list[_StepFacts]]:
    executed = [step for step in facts.steps if step.status]
    pending = [step for step in facts.steps if not step.status]
    # 因失败未执行：run 以失败告终时，计划里没跑的步都归此类（上游失败拖停）。
    failed_pending = pending if facts.verdict == "failed" else []
    plain_pending = [step for step in pending if step not in failed_pending]
    return executed, failed_pending, plain_pending


# --------------------------------------------------------------------------- #
# 一页结论
# --------------------------------------------------------------------------- #

_VERDICT_LABEL = {"completed": "执行完成", "failed": "失败", "cancelled": "已取消", "running": "进行中"}


def _one_pager(facts: _RunFacts, report: StandardsReport) -> str:
    executed, failed_pending, plain_pending = _coverage(facts)
    passed = sum(1 for step in executed if step.status == "ok")
    contract = sum(1 for step in executed if step.verification == "contract")
    execution_only = sum(1 for step in executed if step.verification == "execution_only")
    hits = sum(1 for verdict in report.verdicts if verdict.verdict == "hit")
    misses = sum(1 for verdict in report.verdicts if verdict.verdict == "miss")
    undecidable = sum(1 for verdict in report.verdicts if verdict.verdict == "undecidable")

    lines = [
        f"# 一页结论 · {facts.run_id}",
        "",
        f"**总评**：{_VERDICT_LABEL.get(facts.verdict, facts.verdict)}"
        f"；{passed}/{len(executed)} 步通过（合同证据 {contract} · 仅执行 {execution_only}）",
        "",
    ]
    failed = [step for step in executed if step.status != "ok"]
    if failed:
        lines += ["**关注项**："]
        for step in failed:
            detail = step.error_message or step.error_code or "无附加信息"
            lines.append(f"- ✗ {step.step_id}（{step.tool}）：{step.error_code} — {detail[:200]}")
    else:
        lines += ["**关注项**：本次无失败步骤。"]
    lines += [
        "",
        "**依据分层**：机器核对（合同）"
        f"{contract} 条 · 仅执行 {execution_only} 条 · "
        f"标准命中（评估）：命中 {hits} / 未命中 {misses} / 判不了 {undecidable}",
        "",
        _coverage_block(facts),
        "",
        "残留披露：凭据与个人数据已按规则脱敏；机械规则外模式的残留由使用方评估后外发。",
    ]
    return "\n".join(lines)


def _coverage_block(facts: _RunFacts) -> str:
    executed, failed_pending, plain_pending = _coverage(facts)
    lines = [f"**覆盖说明**：已执行 {len(executed)}/{len(facts.steps)}。"]
    if failed_pending:
        lines.append(f"- 因失败未执行：{'、'.join(step.step_id for step in failed_pending)}")
    if plain_pending:
        lines.append(f"- 未执行：{'、'.join(step.step_id for step in plain_pending)}")
    lines.append("- 未探索区域（资产差集）随知识索引（W5）升级后披露——当前为执行面覆盖。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 证据包（五段式）
# --------------------------------------------------------------------------- #


def _unexplored_block(unexplored: list[str]) -> list[str]:
    """未探索区域行（M7 联动）：空 = 不出现（执行面覆盖原样保留）。"""
    if not unexplored:
        return []
    return [f"- 未探索区域（已知路径中本次未触及 {len(unexplored)} 条）：{'、'.join(unexplored)}"]


def _step_record_lines(step: _StepFacts, clip: int) -> list[str]:
    """逐步执行记录的单步渲染（证据包第 3 段；未执行步一行带过）。"""
    if not step.status:
        gated_note = "（gated，需人批）" if step.gated else ""
        return [f"- ○ {step.step_id}（{step.tool}）：未执行{gated_note}"]
    marker = "✓" if step.status == "ok" else "✗"
    gated_mark = " [写操作·已批]" if step.gated else ""
    lines = [
        f"- {marker} {step.step_id}（{step.tool}）{gated_mark}",
        f"  - 冻结 args：{json.dumps(step.args, ensure_ascii=False, sort_keys=True)}",
    ]
    if step.verification:
        lines.append(f"  - 验证等级：{step.verification}")
    if step.status != "ok":
        lines.append(f"  - 失败：{step.error_code} — {step.error_message[:clip]}")
    else:
        observations_text = json.dumps(step.observations, ensure_ascii=False, default=str)
        if len(observations_text) > clip:
            observations_text = (
                observations_text[:clip] + f"…（截断 {len(observations_text) - clip} 字符，全文见产物库）"
            )
        lines.append(f"  - 观测：{observations_text}")
    if step.artifact_refs:
        lines.append(f"  - 产物引用：{'、'.join(step.artifact_refs)}")
    return lines


def _unexplored_paths(root: str | Path, env_id: str | None, events: Any) -> list[str]:
    """已知路径中本次未触及（M7 联动）；未建档 / 未提供 env_id → 空（执行面覆盖）。"""
    if not env_id:
        return []
    try:
        from .knowledge import coverage

        result = coverage(root, env_id, events)
        return list(result["unexplored"])
    except Exception:  # noqa: BLE001 - 知识档案损坏不阻塞导出，降级执行面
        return []


def _evidence_package(
    root: str | Path,
    facts: _RunFacts,
    report: StandardsReport,
    budget: Budget,
    unexplored: list[str],
) -> str:
    executed, failed_pending, plain_pending = _coverage(facts)
    clip = max(1, int(budget.evidence_clip_chars))
    lines: list[str] = [f"# 证据包 · {facts.run_id}", ""]

    # 1. 目标与环境
    lines += ["## 1. 目标与环境", ""]
    fingerprint = "、".join(f"{key}={value}" for key, value in facts.env_fingerprint.items()) or "（run 未记录指纹）"
    lines.append(f"- 指纹：{fingerprint}（代码与配置版本，结论可复算的锚点）")
    scan = load_environments(root)
    active = next((record for record in scan.valid if record.status == "active"), None)
    if active is not None:
        lines.append(f"- 被测目标：{active.name}（{active.env_id}）→ {active.base_url}，鉴权 {active.auth.type}")
        if active.note:
            lines.append(f"- 备注：{active.note}")
        lines.append("- 注：以上为**当前**激活环境的档案快照；run 时刻的绑定以事件流为准。")
    else:
        lines.append("- 被测目标：未绑定环境（或已取消绑定）")
    lines.append(f"- 生成时间：{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")

    # 2. 结论与依据
    lines += ["", "## 2. 结论与依据", ""]
    lines.append(
        f"- 总评：{_VERDICT_LABEL.get(facts.verdict, facts.verdict)}" + (f"（{facts.reason}）" if facts.reason else "")
    )
    if report.verdicts:
        lines.append("- 标准求值（评估事实，非验证）：")
        for verdict in report.verdicts:
            lines.append(f"  - {verdict.scene}（{verdict.standard_id}）：{verdict.verdict} — {verdict.detail}")
    else:
        lines.append("- 标准求值：标准库无 active 标准，未评估。")

    # 3. 逐步执行记录
    lines += ["", "## 3. 逐步执行记录", ""]
    for step in facts.steps:
        lines += _step_record_lines(step, clip)

    # 4. 覆盖说明
    lines += ["", "## 4. 覆盖说明", "", _coverage_block(facts)]
    if unexplored:
        lines.append(f"- 未探索区域（已知路径中本次未触及 {len(unexplored)} 条）：{'、'.join(unexplored)}")

    # 5. 复现指引
    lines += ["", "## 5. 复现指引", ""]
    env_hint = active.env_id if active is not None else "（先创建并激活环境）"
    lines.append(f"- 环境就绪：确认「{env_hint}」已激活（凭据在环境档案中，**本导出物不含凭据**）。")
    lines.append(
        f"- 重跑：在工作台对同一被测目标重新发起同场景请求；"
        f"完成后可用 /api/standards/compare 对本次（{facts.run_id}）与重跑做差异对照。"
    )
    if failed_pending:
        skipped = ", ".join(step.step_id for step in failed_pending)
        lines.append(f"- 注意：本次 {skipped} 因上游失败未执行——复现时先解决失败步。")
    lines.append("- 残留披露：凭据与个人数据已按规则脱敏；机械规则外模式的残留由使用方评估后外发（PRD 铁律 10）。")
    return "\n".join(lines)
