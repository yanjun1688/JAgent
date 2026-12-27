"""BoundedExplorer 只读有界探索运行时。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...contracts import SideEffect, ToolResult, ToolSpec, canonical_json
from ...harness.artifacts import ArtifactStore
from ...harness.binding import describe_shape
from ...harness.cancellation import current_cancel_event, is_cancelled
from ...harness.registry import ToolRegistry
from ...llm_text import clip, dump, parse_json_object, untrusted_block
from ...model import ModelCallFailed
from ...ports import ModelPort, ModelReply, ModelUnavailable, ToolCall, ToolCallingModelPort
from ...providers import capability_name_for_tool
from .contracts import BoundedResult, BoundedStatus, BoundedTask, ToolEvidence

_FORBIDDEN_PREFIXES = ("subagent.", "bounded.")

_SYSTEM_PROMPT = """你是 JAgent 的只读有界探索器（BoundedExplorer）。
你的职责是在给定只读工具白名单与硬预算内，按线索逐步调用只读工具查清问题并收敛结论。

规则（必须遵守）：
1. 只能调用工具清单里列出的只读工具，禁止虚构工具名或输出写操作请求。
2. 只能输出一个 JSON 对象，支持两种动作：
   - 发起只读查询：{"action":"call","calls":[{"tool":"<工具名>","args":{},"why":"一句话原因"}]}
   - 给出最终结论：{"action":"conclude","answer":"简洁结论","findings":{},"gaps":[]}
3. 至少有一次成功调用只读工具后，才能输出 conclude；无法查清的缺口如实填入 gaps。
"""


_FC_SYSTEM_PROMPT = """你是 JAgent 的只读有界探索器（BoundedExplorer）。
你的职责是在给定只读工具白名单与硬预算内，按线索逐步调用只读工具查清问题并收敛结论。

规则（必须遵守）：
1. 通过提供的原生只读工具函数发起查询；禁止虚构工具名或输出写操作请求。
2. 至少有一次成功调用只读工具后，才能调用 conclude 工具提交最终结论（answer / findings / gaps）。
3. 无法查清的缺口如实填入 gaps，严禁编造未观测的事实。
"""

_CONCLUDE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "conclude",
        "description": "完成只读探索后提交最终结论、结构化发现与未查清的缺口。",
        "parameters": {
            "type": "object",
            "properties": {
                "answer": {"type": "string", "description": "简洁明确的最终结论"},
                "findings": {"type": "object", "description": "结构化关键发现"},
                "gaps": {"type": "array", "items": {"type": "string"}, "description": "未能查清的缺口列表"},
            },
            "required": ["answer"],
        },
    },
}


def is_readonly_tool(spec: ToolSpec) -> bool:
    """判断工具是否允许进入 bounded 只读笼子（Fail-Closed）。"""
    return bool(spec.readonly) and spec.side_effect is SideEffect.NONE and not spec.name.startswith(_FORBIDDEN_PREFIXES)


def _matches_namespace(tool_name: str, namespaces: Sequence[str]) -> bool:
    if not namespaces:
        return True
    folded_tool = tool_name.casefold()
    for raw_ns in namespaces:
        ns = str(raw_ns).strip().casefold()
        if not ns:
            continue
        if ns == "local" and folded_tool.startswith(("fs.", "shell.")):
            return True
        if folded_tool.startswith(f"{ns}."):
            return True
    return False


def filter_readonly_tools(
    registry: ToolRegistry,
    *,
    allowed_tools: Sequence[str] = (),
    namespaces: Sequence[str] = (),
) -> tuple[ToolSpec, ...]:
    """按白名单或命名空间过滤出只读、无副作用且非嵌套的工具契约。"""
    if allowed_tools:
        selected: dict[str, ToolSpec] = {}
        for name in allowed_tools:
            try:
                spec = registry.get(name)
            except KeyError as exc:
                raise ValueError(f"unknown tool: {name!r}") from exc
            if not is_readonly_tool(spec):
                raise ValueError(f"tool {name!r} is not allowed in bounded read-only mode")
            selected[spec.name] = spec
        return tuple(selected[name] for name in sorted(selected))

    matched = [
        spec for spec in registry.specs() if is_readonly_tool(spec) and _matches_namespace(spec.name, namespaces)
    ]
    matched.sort(key=lambda item: item.name)
    return tuple(matched)


@dataclass
class _ExploreSession:
    task: BoundedTask
    deadline: float
    iterations: int = 0
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    evidence: list[ToolEvidence] = field(default_factory=list)
    feedback: str = ""
    cancel: threading.Event | None = None
    journal: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)

    def record(self, kind: str, **fields: Any) -> None:
        self.journal.append({"seq": len(self.journal) + 1, "kind": kind, **fields})


class BoundedExplorer:
    """只读多跳有界探索引擎。"""

    def __init__(
        self,
        model: ModelPort,
        registry: ToolRegistry,
        artifacts: ArtifactStore,
        *,
        workspace: Path,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._registry = registry
        self._artifacts = artifacts
        self._workspace = Path(workspace)
        self._clock = clock

    def run(
        self,
        task: BoundedTask,
        *,
        namespaces: Sequence[str] = (),
        cancel: threading.Event | None = None,
    ) -> BoundedResult:
        """在只读工具白名单与硬预算内执行多跳探索并落盘账本。"""
        task.validate()
        specs = filter_readonly_tools(self._registry, allowed_tools=task.allowed_tools, namespaces=namespaces)
        effective_cancel = cancel if cancel is not None else current_cancel_event()
        session = _ExploreSession(
            task=task,
            deadline=self._clock() + float(task.budget.max_wall_s),
            cancel=effective_cancel,
        )
        session.record(
            "task_started",
            goal=task.goal,
            tools=[s.name for s in specs],
            budget=task.budget.to_dict(),
        )
        if not specs:
            session.record("no_readonly_tools")
            return self._build_result(session, BoundedStatus.ERROR, unresolved=("no_readonly_tools",))
        try:
            return self._loop(session, specs)
        except (ModelUnavailable, ModelCallFailed) as exc:
            session.record("model_error", error=str(exc))
            return self._build_result(session, BoundedStatus.ERROR, unresolved=(f"model_error:{exc}",))

    def _loop(self, session: _ExploreSession, specs: tuple[ToolSpec, ...]) -> BoundedResult:
        by_name = {spec.name: spec for spec in specs}
        use_fc = isinstance(self._model, ToolCallingModelPort)
        fc_tools, fn_to_tool = _build_fc_tools(specs) if use_fc else ([], {})
        if use_fc and not session.messages:
            session.messages = _init_fc_messages(session)
        while True:
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)
            pre_issue = _pre_turn_issue(session, self._clock())
            if pre_issue is not None:
                session.record("budget_exhausted", reason=pre_issue)
                return self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(pre_issue,))

            session.iterations += 1
            reply = self._call_model(session, specs, fc_tools)
            session.tokens_in += max(0, int(getattr(reply, "tokens_in", 0) or 0))
            session.tokens_out += max(0, int(getattr(reply, "tokens_out", 0) or 0))
            session.record(
                "turn",
                iteration=session.iterations,
                tokens_in=session.tokens_in,
                tokens_out=session.tokens_out,
            )
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)

            post_issue = _post_llm_issue(session, self._clock())
            if post_issue is not None:
                session.record("budget_exhausted", reason=post_issue)
                return self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(post_issue,))

            tool_calls = tuple(getattr(reply, "tool_calls", ()) or ())
            if tool_calls:
                outcome = self._handle_fc_tool_calls(session, by_name, fn_to_tool, reply, tool_calls)
            else:
                raw_text = str(getattr(reply, "text", "") or "")
                outcome = self._dispatch_reply(session, by_name, raw_text)
                if outcome is None and use_fc:
                    session.messages.append({"role": "assistant", "content": raw_text})
                    session.messages.append({"role": "user", "content": session.feedback})
            if outcome is not None:
                return outcome

    def _call_model(
        self,
        session: _ExploreSession,
        specs: tuple[ToolSpec, ...],
        fc_tools: list[dict[str, Any]],
    ) -> ModelReply:
        if isinstance(self._model, ToolCallingModelPort):
            return self._model.complete_messages(
                messages=session.messages,
                tools=fc_tools,
                temperature=0.0,
            )
        return self._model.complete(system=_SYSTEM_PROMPT, prompt=_build_prompt(session, specs), temperature=0.0)

    def _handle_fc_tool_calls(
        self,
        session: _ExploreSession,
        by_name: dict[str, ToolSpec],
        fn_to_tool: dict[str, str],
        reply: ModelReply,
        tool_calls: tuple[ToolCall, ...],
    ) -> BoundedResult | None:
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": str(getattr(reply, "text", "") or ""),
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments},
                }
                for tc in tool_calls
            ],
        }
        reasoning = str(getattr(reply, "reasoning_content", "") or "")
        if reasoning:
            assistant_msg["reasoning_content"] = reasoning
        session.messages.append(assistant_msg)

        limit = session.task.budget.max_calls_per_turn
        for idx, tc in enumerate(tool_calls):
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)
            tool_msg, terminal = self._dispatch_one_fc_call(session, by_name, fn_to_tool, tc, idx=idx, limit=limit)
            session.messages.append({"role": "tool", "tool_call_id": tc.id, "content": tool_msg})
            if terminal is not None:
                return terminal
        return None

    def _dispatch_one_fc_call(
        self,
        session: _ExploreSession,
        by_name: dict[str, ToolSpec],
        fn_to_tool: dict[str, str],
        tc: ToolCall,
        *,
        idx: int,
        limit: int,
    ) -> tuple[str, BoundedResult | None]:
        try:
            args = json.loads(tc.arguments or "{}")
        except ValueError as exc:
            session.record("invalid_tool_args", tool=tc.name, error=str(exc))
            return f"参数不是合法 JSON：{exc}", None
        if not isinstance(args, dict):
            return "工具参数必须是 JSON 对象。", None

        if tc.name == "conclude":
            terminal = self._handle_conclude(session, args)
            return ("ok", terminal) if terminal is not None else (session.feedback, None)

        if idx >= limit:
            return f"单轮最多执行 {limit} 个调用，已跳过后续调用，请在下一轮补充。", None
        if session.tool_calls >= session.task.budget.max_tool_calls:
            reason = "budget_exhausted:max_tool_calls"
            session.record("budget_exhausted", reason=reason)
            return reason, self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(reason,))

        tool_name = fn_to_tool.get(tc.name, tc.name)
        feedback_lines: list[str] = []
        issue = self._run_one_call(session, by_name, {"tool": tool_name, "args": args}, feedback_lines)
        if issue is not None:
            return issue, self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(issue,))
        return "\n\n".join(feedback_lines) or "ok", None

    def _dispatch_reply(
        self,
        session: _ExploreSession,
        by_name: dict[str, ToolSpec],
        raw_text: str,
    ) -> BoundedResult | None:
        data = parse_json_object(raw_text, prefer_keys=("action",))
        if data is None:
            session.record("invalid_model_output", raw=clip(raw_text, 400))
            session.feedback = "输出必须是包含 action 字段的合法 JSON 对象，请重试。"
            return None
        action = str(data.get("action") or "").strip().lower()
        if action == "conclude":
            return self._handle_conclude(session, data)
        if action == "call":
            return self._handle_calls(session, by_name, data)
        session.record("unknown_action", action=action)
        session.feedback = f"未知 action {action!r}，只支持 'call' 或 'conclude'。"
        return None

    def _cancelled_result(self, session: _ExploreSession) -> BoundedResult:
        session.record("cancelled")
        return self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=("cancelled",))

    def _handle_conclude(self, session: _ExploreSession, data: dict[str, Any]) -> BoundedResult | None:
        if not any(ev.ok for ev in session.evidence):
            session.record("conclude_rejected", reason="no_successful_tool_call")
            session.feedback = "尚未有成功调用的只读工具，不能 conclude，请先调用工具取证。"
            return None
        findings = data.get("findings", {})
        if not isinstance(findings, dict):
            session.feedback = "conclude 的 findings 必须是 JSON 对象。"
            return None
        raw_gaps = data.get("gaps") or ()
        gaps = tuple(str(g).strip() for g in raw_gaps if str(g).strip()) if isinstance(raw_gaps, list) else ()
        answer = str(data.get("answer") or "").strip()
        session.record("conclude", answer=clip(answer, 400), gaps=list(gaps))
        return self._build_result(session, BoundedStatus.COMPLETED, answer=answer, findings=findings, gaps=gaps)

    def _handle_calls(
        self,
        session: _ExploreSession,
        by_name: dict[str, ToolSpec],
        data: dict[str, Any],
    ) -> BoundedResult | None:
        calls = _extract_calls(data)
        limit = session.task.budget.max_calls_per_turn
        if not calls:
            session.feedback = "calls 必须是非空数组。"
            return None
        truncated_count = max(0, len(calls) - limit)
        batch = calls[:limit]

        feedback_lines: list[str] = []
        for entry in batch:
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)
            if session.tool_calls >= session.task.budget.max_tool_calls:
                reason = "budget_exhausted:max_tool_calls"
                session.record("budget_exhausted", reason=reason)
                return self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(reason,))
            issue = self._run_one_call(session, by_name, entry, feedback_lines)
            if issue is not None:
                return self._build_result(session, BoundedStatus.UNRESOLVED, unresolved=(issue,))
        if truncated_count > 0:
            feedback_lines.append(
                f"单轮最多执行 {limit} 个调用，已执行前 {limit} 个（省略 {truncated_count} 个），"
                "如需继续请在下一轮补充。"
            )
        session.feedback = "\n\n".join(feedback_lines)
        return None

    def _run_one_call(
        self,
        session: _ExploreSession,
        by_name: dict[str, ToolSpec],
        entry: dict[str, Any],
        feedback_lines: list[str],
    ) -> str | None:
        tool_name = str(entry.get("tool") or "").strip()
        args = entry.get("args", {})
        spec = by_name.get(tool_name)
        if spec is None:
            session.record("tool_rejected", tool=tool_name)
            feedback_lines.append(f"[{tool_name}] 拒绝：不在允许的只读工具白名单内。")
            return None
        if not isinstance(args, dict):
            feedback_lines.append(f"[{tool_name}] 拒绝：args 必须是 JSON 对象。")
            return None
        remaining_s = session.deadline - self._clock()
        if remaining_s <= 0.0:
            session.record("budget_exhausted", reason="budget_exhausted:max_wall_s")
            return "budget_exhausted:max_wall_s"

        result = _invoke_readonly(self._registry, tool_name, args, self._workspace, min(spec.timeout_s, remaining_s))
        session.tool_calls += 1
        evidence, obs_text = self._record_tool_result(session, tool_name, args, result)
        session.evidence.append(evidence)
        feedback_lines.append(obs_text)
        return None

    def _record_tool_result(
        self,
        session: _ExploreSession,
        tool_name: str,
        args: dict[str, Any],
        result: ToolResult,
    ) -> tuple[ToolEvidence, str]:
        payload = {"ok": result.ok, "data": result.data, "error_code": result.error_code, "error": result.error_message}
        artifact_id = self._artifacts.put_text(dump(payload), mime="application/json").artifact_id
        preview = clip(
            dump(result.data if result.ok else {"error": result.error_message}), session.task.budget.max_obs_chars
        )
        shape = describe_shape(result.data) if result.ok and result.data else {}
        evidence = ToolEvidence(
            tool=tool_name,
            args=args,
            ok=result.ok,
            artifact_id=artifact_id,
            error_code=str(result.error_code or ""),
            summary=clip(preview, 200),
        )
        session.record(
            "tool_call", tool=tool_name, ok=result.ok, artifact_id=artifact_id, error_code=evidence.error_code
        )
        obs_text = f"[{tool_name}] ok={result.ok} artifact={artifact_id}\nshape={dump(shape)}\n{preview}"
        return evidence, obs_text

    def _build_result(
        self,
        session: _ExploreSession,
        status: BoundedStatus,
        *,
        answer: str = "",
        findings: dict[str, Any] | None = None,
        gaps: tuple[str, ...] = (),
        unresolved: tuple[str, ...] = (),
    ) -> BoundedResult:
        journal_text = "\n".join(canonical_json(item) for item in session.journal)
        journal_id = self._artifacts.put_text(journal_text, mime="application/x-ndjson").artifact_id
        result = BoundedResult(
            status=status,
            answer=answer,
            findings=findings or {},
            evidence=tuple(session.evidence),
            gaps=gaps,
            iterations=session.iterations,
            tool_calls=session.tool_calls,
            tokens_in=session.tokens_in,
            tokens_out=session.tokens_out,
            journal_artifact=journal_id,
            unresolved=unresolved,
        )
        result.validate()
        return result


def _extract_calls(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw_calls = data.get("calls")
    if isinstance(raw_calls, list):
        return [item for item in raw_calls if isinstance(item, dict)]
    if "tool" in data:
        return [{"tool": data.get("tool"), "args": data.get("args", {})}]
    return []


def _invoke_readonly(
    registry: ToolRegistry,
    tool_name: str,
    args: dict[str, Any],
    workspace: Path,
    timeout: float,
) -> ToolResult:
    try:
        return registry.call(tool_name, args, workspace=workspace, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 工具异常收敛成观测
        return ToolResult(ok=False, error_code="tool_exception", error_message=f"{type(exc).__name__}: {exc}")


def _pre_turn_issue(session: _ExploreSession, now: float) -> str | None:
    budget = session.task.budget
    if now >= session.deadline:
        return "budget_exhausted:max_wall_s"
    if session.tokens_in + session.tokens_out > budget.max_tokens:
        return "budget_exhausted:max_tokens"
    if session.iterations >= budget.max_iterations:
        return "budget_exhausted:max_iterations"
    return None


def _post_llm_issue(session: _ExploreSession, now: float) -> str | None:
    if session.tokens_in + session.tokens_out > session.task.budget.max_tokens:
        return "budget_exhausted:max_tokens"
    if now >= session.deadline:
        return "budget_exhausted:max_wall_s"
    return None


def _build_prompt(session: _ExploreSession, specs: tuple[ToolSpec, ...]) -> str:
    budget = session.task.budget
    tool_catalog = [{"name": s.name, "description": s.description, "args_schema": s.args_schema} for s in specs]
    lines = [
        f"探索目标：{session.task.goal}",
        (
            f"预算进度：iterations={session.iterations}/{budget.max_iterations}, "
            f"tool_calls={session.tool_calls}/{budget.max_tool_calls}"
        ),
        *untrusted_block("## 允许的只读工具", dump(tool_catalog).splitlines(), tag="tools", payload=dump(tool_catalog)),
    ]
    if session.task.context:
        ctx = dump(session.task.context)
        lines.extend(untrusted_block("## 已知上下文", ctx.splitlines(), tag="context", payload=ctx))
    if session.evidence:
        ev_text = clip(
            "\n".join(f"- {ev.tool}({dump(ev.args)}) ok={ev.ok}: {ev.summary}" for ev in session.evidence),
            3000,
        )
        lines.extend(
            untrusted_block(
                "## 已完成只读查询（勿重复相同参数）",
                ev_text.splitlines(),
                tag="prior-evidence",
                payload=ev_text,
            )
        )
    if session.feedback:
        lines.extend(
            untrusted_block("## 上一轮只读观测", session.feedback.splitlines(), tag="obs", payload=session.feedback)
        )
    return "\n".join(lines)


def _build_fc_tools(specs: tuple[ToolSpec, ...]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    tools: list[dict[str, Any]] = []
    fn_to_tool: dict[str, str] = {}
    for spec in specs:
        fn_name = capability_name_for_tool(spec.name)
        if fn_name in fn_to_tool and fn_to_tool[fn_name] != spec.name:
            fn_name = f"{fn_name[:58]}_{len(fn_to_tool)}"
        fn_to_tool[fn_name] = spec.name
        schema = spec.args_schema if isinstance(spec.args_schema, dict) else {"type": "object", "properties": {}}
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": fn_name,
                    "description": clip(spec.description or f"调用只读工具 {spec.name}", 500),
                    "parameters": schema,
                },
            }
        )
    tools.append(_CONCLUDE_TOOL)
    return tools, fn_to_tool


def _init_fc_messages(session: _ExploreSession) -> list[dict[str, Any]]:
    budget = session.task.budget
    lines = [
        f"探索目标：{session.task.goal}",
        f"硬预算：max_iterations={budget.max_iterations}, max_tool_calls={budget.max_tool_calls}, "
        f"max_calls_per_turn={budget.max_calls_per_turn}",
    ]
    if session.task.context:
        ctx = dump(session.task.context)
        lines.extend(untrusted_block("## 已知上下文", ctx.splitlines(), tag="context", payload=ctx))
    return [
        {"role": "system", "content": _FC_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]
