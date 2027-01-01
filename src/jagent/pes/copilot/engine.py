"""DSH 驱动的自然语言 AI Copilot 调度引擎（支持后置验真、Stop Guard、原生 Function Calling 与 SSE 流式）。"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..context.assembler import ContextAssembler, assemble_context_for
from ..context.compaction import CompactionService, project_derived_history
from ..context.contributors import RuntimeContextItem
from ..context.log_store import ContextLogStore
from ..context.models import PromptSection, estimate_tokens, utc_now
from ..model import ModelCallFailed
from ..ports import ModelPort, ModelUnavailable, NoModel, ToolCallingModelPort
from .hooks import ToolCallContext
from .tool_routing import initial_tool_names
from .tools import CopilotToolRegistry, summarize_tool_result

_UNGROUNDED_CLAIM_RE = re.compile(
    r"已(?:经)?(?:为您|帮你|帮您)?(?:查看|检查|读取|查询|列出|保存|打开|写入|创建|注册|启动|停止|部署|重启|"
    r"删除|修改|更新|执行|运行|测试|生成|导入|诊断|审批|批准|拒绝|确认|设置|切换|修复|解决|完成|同步|"
    r"推送|提交|合并|调用|分析|汇总|验证|通过)"
)
_IMPERATIVE_RE = re.compile(r"帮我|请|麻烦|给我|替我|立即|直接|现在|开始|继续|我要|需要你|能不能|可以帮")
_ACTION_WORD_RE = re.compile(
    r"启动|注册|删除|创建|保存|修改|更新|导入|运行|执行|批准|拒绝|生成|读取|查看|查询|列出|"
    r"汇总|检查|诊断|部署|重启|停止|切换|设置|日志|结果|状态|用例|服务|项目|凭据|模型提供方"
)
_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "context length",
    "context window",
    "context overflow",
    "maximum context",
    "max context",
    "too many tokens",
    "token limit",
    "maximum number of tokens",
    "reduce the length of the messages",
    "上下文过长",
    "上下文长度",
    "超过上下文",
)
_SECRET_ARG_KEYS = frozenset(
    {"secret", "api_key", "password", "token", "access_token", "refresh_token", "authorization"}
)
_APPROVAL_TOOLS = frozenset({"ops_decide_execution", "studio_decide_run"})
_APPROVE_COMMAND_RE = re.compile(
    r"^(?:请|好的|好|那就|那)?[，,\s]*(?:批准|同意|确认|确认执行|批准执行|同意执行|按计划执行|继续执行|执行吧|"
    r"全部批准|批准全部|都批准|同意全部|approve|approved|yes|ok)(?:执行)?(?:吧|啊|呀)?[。.!！~\s]*$",
    re.IGNORECASE,
)
_REJECT_COMMAND_RE = re.compile(
    r"^(?:请|好的|好|那就|那)?[，,\s]*(?:拒绝|不同意|不批准|取消|不要执行|reject|rejected|no|cancel)"
    r"(?:执行|这个|它|吧|啊|呀)?[。.!！~\s]*$",
    re.IGNORECASE,
)


def _redact_sensitive(value: Any) -> Any:
    """Mask secret-bearing tool arguments before they enter model-facing logs/traces."""
    if isinstance(value, Mapping):
        return {
            key: "***" if str(key).strip().lower() in _SECRET_ARG_KEYS else _redact_sensitive(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_sensitive(item) for item in value]
    return value


def _redact_arguments_json(arguments: str) -> str:
    """Redact secret fields inside a tool-call arguments JSON string before persisting it."""
    try:
        parsed = json.loads(arguments)
    except (TypeError, ValueError):
        return arguments
    if not isinstance(parsed, Mapping):
        return arguments
    return json.dumps(_redact_sensitive(dict(parsed)), ensure_ascii=False, separators=(",", ":"))


def _stable_digest(value: Any) -> str:
    """Stable digest for server-side tool evidence receipts."""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def requested_approval_action(message: str) -> str | None:
    """Deterministically recognize an explicit user confirmation/rejection message."""
    text = (message or "").strip()
    if _APPROVE_COMMAND_RE.fullmatch(text):
        return "approve"
    if _REJECT_COMMAND_RE.fullmatch(text):
        return "reject"
    return None


def _decision_category(decision: Any) -> str:
    text = str(decision or "").strip().lower()
    if text in ("approve", "approved", "yes", "ok", "1", "true"):
        return "approve"
    if text in ("reject", "rejected", "no", "0", "false", "cancel"):
        return "reject"
    return ""


def _derive_session_title(content: str) -> str:
    """从首条用户消息提炼简洁的任务标题（<=20 字）。"""
    text = " ".join((content or "").split())
    for prefix in ("请帮我", "帮我", "请问", "麻烦", "给我", "能不能", "可以"):
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix) :].strip()
            break
    text = text.strip("，。！？：:,.!? ")
    if not text:
        text = " ".join((content or "").split())
    return text[:20] if len(text) <= 20 else f"{text[:19]}…"


def _extract_json_action(text: str) -> dict[str, Any] | None:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
        return dict(parsed) if isinstance(parsed, Mapping) else None
    except ValueError:
        return None


def _is_overflow_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _OVERFLOW_MARKERS)


def guard_final_reply(
    reply: str, traces: Sequence[Mapping[str, Any]], *, user_message: str = ""
) -> tuple[str, dict[str, Any]]:
    """Stop / Completion Guard：出口核验本轮工具证据，防止把未做/待审/失败说成已完成。"""
    text = (reply or "").strip() or "已完成。"
    if not traces:
        if _UNGROUNDED_CLAIM_RE.search(text):
            note = "[系统核验] 本轮未调用任何业务工具，以上仅为文本说明，未产生实际变更。"
            return f"{text}\n\n{note}", {"grounded": False, "status": "ungrounded_claim"}
        if user_message and _IMPERATIVE_RE.search(user_message) and _ACTION_WORD_RE.search(user_message):
            note = "[系统核验] 本轮未调用任何工具，无法确认或执行该请求；以上仅为文本说明，不代表已查询或已操作。"
            return f"{text}\n\n{note}", {"grounded": False, "status": "ungrounded_no_tool"}
        return text, {"grounded": True, "status": "no_tools"}

    awaiting = [
        str(t.get("tool") or "")
        for t in traces
        if isinstance(t.get("data"), Mapping) and t["data"].get("status") == "awaiting_approval"
    ]
    if awaiting:
        note = (
            f"[系统核验] 存在待人工审批的高危操作（{', '.join(awaiting)}），尚未实际执行；"
            "请回复「批准」或「拒绝」（也可以在卡片中操作）。"
        )
        if note not in text:
            text = f"{text}\n\n{note}"
        return text, {"grounded": True, "status": "awaiting_approval"}

    failed = [str(t.get("tool") or "") for t in traces if not t.get("ok") or t.get("verified") is False]
    if failed:
        note = f"[系统核验] 注意：以下工具未通过校验或执行失败（{', '.join(failed)}），请勿视为已完成。"
        if note not in text:
            text = f"{text}\n\n{note}"
        return text, {"grounded": True, "status": "partial_or_failed"}

    return text, {"grounded": True, "status": "verified"}


class CopilotEngine:
    """多轮会话 + 原生/JSON 双模 ReAct 工具调度 + Stop Guard + SSE 流式。"""

    def __init__(
        self,
        *,
        assembler: ContextAssembler,
        log_store: ContextLogStore,
        compaction: CompactionService,
        registry: CopilotToolRegistry,
        model: ModelPort | None = None,
        max_steps: int = 12,
        artifacts: Any = None,
        obs_char_budget: int = 32_000,
    ) -> None:
        self.assembler = assembler
        self.log_store = log_store
        self.compaction = compaction
        self.registry = registry
        self.model: ModelPort = model or NoModel()
        self.max_steps = max(1, int(max_steps))
        self.artifacts = artifacts
        self.obs_char_budget = max(256, int(obs_char_budget))
        self._loaded_tools: dict[str, set[str]] = {}
        self._turn_user_messages: dict[str, str] = {}

    def _role_prompt(self, *, native: bool = False) -> str:
        base = (
            "你是 JAgent 工程平台总控 AI Copilot，负责通过工具编排帮用户完成 API 测试、AIOps 运维与工作区文件操作。\n"
            "工具按需加载：本轮只提供与当前任务相关的一小部分工具（Native 见 tools 参数，"
            "JSON 模式见每步的「本轮可用工具」目录）。严禁调用未提供的工具名，"
            "严禁编造参数、exec_id/run_id 或执行结果。\n"
            "需要更多能力时，先调用 tool_search(query, category) 搜索；返回的工具会在下一步自动加载，"
            "也可用 tool_load(tool_names) 显式加载。\n"
            "规则：优先只读探测，再按需执行；若工具返回 awaiting_approval 或 failed，请如实告知用户。\n"
            "遇到 awaiting_approval：把 exec_id/run_id 和影响告诉用户，并请用户回复「批准」或「拒绝」；"
            "只有用户当前消息明确是批准/拒绝后，才可调用对应 decide 工具，绝不能自行审批或绕过。\n"
            "用户要启动服务但 ops_list_services 找不到时：先询问必要的工作区路径等信息，"
            "再 ops_register_service 登记并 ops_start_service 启动。\n"
            "用户一句话要求把 OpenAPI 接入并跑测试时：优先调用 studio_onboard_and_run 完成整条链路；"
            "缺少 spec_url/spec_content 或 base_url 时先向用户确认。"
        )
        if native:
            return base + "\n请直接通过工具调用完成操作，并在最后直接用清晰自然的中文回复用户（不要包裹 JSON）。"
        return (
            base + "\n若使用文本模式输出决策，每一步必须严格输出一个 JSON 对象：\n"
            '1) 调用工具：{"action": "call_tool", "tool": "工具名", "args": {...}}\n'
            '2) 给出最终答复：{"action": "final", "reply": "面向用户的清晰中文答复"}'
        )

    def _used_tool_names(self, session_id: str) -> set[str]:
        names: set[str] = set()
        for event in self.log_store.read_events(session_id):
            if event.kind == "copilot/tool_result":
                result = event.payload.get("result")
                if isinstance(result, Mapping) and result.get("executed") is not True:
                    continue
                name = str(event.payload.get("tool") or "").strip()
                if name:
                    names.add(name)
        return names

    def _prepare_tool_loading(self, session_id: str, user_message: str) -> set[str]:
        """Compute the per-session exposed tool set (intent bundle + prior usage + pending approvals)."""
        known = self.registry.known_tool_names()
        loaded = set(self._loaded_tools.get(session_id, set())) | self._used_tool_names(session_id)
        loaded |= initial_tool_names(user_message, known, self.registry.category_map())
        if self._pending_approval_targets(session_id):
            loaded.update({"ops_decide_execution", "studio_decide_run"} & known)
        loaded &= known
        loaded.update({"tool_search", "tool_load"} & known)
        self._loaded_tools[session_id] = loaded
        return loaded

    def _exposed_tool_names(self, session_id: str) -> set[str]:
        known = self.registry.known_tool_names()
        names = set(self._loaded_tools.get(session_id, set())) & known
        names.update({"tool_search", "tool_load"} & known)
        return names

    def _apply_tool_discovery_result(self, session_id: str, tool_name: str, result: Mapping[str, Any]) -> None:
        """tool_search results auto-load for the next step; tool_load validates then loads explicitly."""
        if not result.get("ok"):
            return
        data = result.get("data")
        if not isinstance(data, Mapping):
            return
        names: list[str] = []
        if tool_name == "tool_search":
            for item in data.get("results") or ():
                if isinstance(item, Mapping) and item.get("name"):
                    names.append(str(item["name"]))
        elif tool_name == "tool_load":
            for item in data.get("loaded") or ():
                names.append(str(item))
        if names:
            known = self.registry.known_tool_names()
            loaded = self._loaded_tools.setdefault(session_id, set())
            loaded.update(name for name in names if name in known)

    def _session_summary(self, session_id: str) -> dict[str, Any]:
        events = self.log_store.read_events(session_id)
        meta = next((e for e in reversed(events) if e.kind == "copilot/meta"), None)
        title = str((meta.payload if meta else {}).get("title") or "").strip()
        if not title or title == "新对话":
            first_user = next((e for e in events if e.kind == "turn/user"), None)
            if first_user is not None:
                title = _derive_session_title(str(first_user.payload.get("content") or ""))
        title = title or session_id
        created_at = events[0].ts if events else utc_now()
        updated_at = events[-1].ts if events else created_at
        msg_count = sum(1 for e in events if e.kind in ("turn/user", "turn/assistant"))
        inspected = self.assembler.inspect_session(session_id)
        return {
            "session_id": session_id,
            "title": title,
            "created_at": created_at,
            "updated_at": updated_at,
            "message_count": msg_count,
            "latest_prefix_hash": inspected["latest_prefix_hash"],
            "compactions_count": inspected["compactions_count"],
            "total_tokens_est": inspected["total_tokens_est"],
        }

    def create_session(self, title: str = "") -> dict[str, Any]:
        session_id = f"chat_{uuid.uuid4().hex[:8]}"
        self.log_store.append(session_id, "copilot/meta", {"title": title.strip() or "新对话"})
        return self._session_summary(session_id)

    def list_sessions(self) -> list[dict[str, Any]]:
        sids = [s for s in self.log_store.list_sessions() if s.startswith("chat_")]
        items = [self._session_summary(sid) for sid in sids]
        items.sort(key=lambda x: str(x["updated_at"]), reverse=True)
        return items

    def get_session(self, session_id: str) -> dict[str, Any]:
        events = self.log_store.read_events(session_id)
        if not events:
            raise KeyError(f"session not found: {session_id}")
        messages: list[dict[str, Any]] = []
        for ev in events:
            if ev.kind == "turn/user":
                messages.append({"role": "user", "content": str(ev.payload.get("content") or ""), "ts": ev.ts})
            elif ev.kind == "turn/assistant":
                messages.append(
                    {
                        "role": "assistant",
                        "content": str(ev.payload.get("content") or ""),
                        "tool_calls": list(ev.payload.get("tool_calls") or ()),
                        "ts": ev.ts,
                    }
                )
        summary = self._session_summary(session_id)
        return {**summary, "messages": messages, "context": self.assembler.inspect_session(session_id)}

    def delete_session(self, session_id: str) -> bool:
        return self.log_store.delete_session(session_id)

    def _format_observation(self, raw: Mapping[str, Any]) -> str:
        text = json.dumps(raw, ensure_ascii=False)
        if len(text) <= self.obs_char_budget:
            return text
        head_len = min(16_000, self.obs_char_budget // 2)
        tail_len = min(4_000, self.obs_char_budget // 4)
        note = f"完整输出共 {len(text)} 字符已截断"
        if self.artifacts is not None:
            ref = self.artifacts.put_text(text, mime="application/json")
            note = f"完整输出共 {len(text)} 字符已外置至 /api/artifacts/{ref.artifact_id}"
        return f"{text[:head_len]}\n...[{note}]...\n{text[-tail_len:]}"

    def _build_loop_prompt(self, derived: list[dict[str, Any]], tool_catalog: str = "") -> str:
        """Render the log-derived history (including tool calls/results) for JSON mode."""
        lines: list[str] = []
        call_names: dict[str, str] = {}
        for message in derived:
            role = str(message.get("role") or "")
            content = str(message.get("content") or "")
            if role == "assistant" and message.get("tool_calls"):
                if content:
                    lines.append(f"[assistant] {content}")
                for call in message.get("tool_calls") or ():
                    if not isinstance(call, Mapping):
                        continue
                    raw_function = call.get("function")
                    function: Mapping[str, Any] = raw_function if isinstance(raw_function, Mapping) else {}
                    name = str(function.get("name") or "")
                    arguments = str(function.get("arguments") or "{}")
                    call_id = str(call.get("id") or "")
                    call_names[call_id] = name
                    lines.append(f"[assistant 调用工具] {name}({arguments})")
                continue
            if role == "tool":
                call_id = str(message.get("tool_call_id") or "")
                name = call_names.get(call_id, "")
                label = f" {name}" if name else ""
                lines.append(f"[tool 结果{label}]\n{content}")
                continue
            lines.append(f"[{role}] {content}")
        history = "\n".join(lines) if lines else "(无)"
        parts: list[str] = []
        if tool_catalog:
            parts.append("本轮可用工具（按需加载；需要更多先调用 tool_search）：\n" + tool_catalog)
        parts.append(f"历史对话（含工具调用与结果）：\n{history}")
        parts.append("请输出下一步 JSON 决策（call_tool 或 final）：")
        return "\n\n".join(parts)

    def _pending_approval_targets(self, session_id: str) -> set[str]:
        """IDs of approval-gated work previously surfaced in this chat session."""
        targets: set[str] = set()
        for event in self.log_store.read_events(session_id):
            if event.kind != "copilot/tool_result":
                continue
            result = event.payload.get("result")
            if not isinstance(result, Mapping):
                continue
            data = result.get("data")
            if not isinstance(data, Mapping):
                continue
            if str(data.get("status") or "") not in ("awaiting_approval", "pending_approval", "waiting_human"):
                continue
            for key in ("exec_id", "run_id"):
                value = data.get(key)
                if value:
                    targets.add(str(value))
        return targets

    def _approval_scope(self, session_id: str, user_message: str) -> dict[str, str]:
        action = requested_approval_action(user_message)
        if action is None:
            return {}
        return {target: action for target in self._pending_approval_targets(session_id)}

    @staticmethod
    def _approval_block_reason(
        tool_name: str, args: Mapping[str, Any], approval_scope: Mapping[str, str]
    ) -> str | None:
        """Deny approval decisions unless the current user message explicitly granted them."""
        if tool_name not in _APPROVAL_TOOLS:
            return None
        target = str(args.get("exec_id") or args.get("run_id") or "").strip()
        category = _decision_category(args.get("decision"))
        if not target or category not in ("approve", "reject"):
            return "审批工具需要有效的目标 ID（exec_id/run_id）和 decision=approve/reject"
        if approval_scope.get(target) != category:
            return "需要用户在当前消息中明确回复「批准」或「拒绝」后才能执行该审批；模型不得自行批准或拒绝待审操作。"
        return None

    def _record_tool_exec(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
        traces: list[dict[str, Any]],
        *,
        call_id: str,
        approval_scope: Mapping[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        unloaded_reason: str | None = None
        if tool_name not in self._exposed_tool_names(session_id):
            unloaded_reason = (
                f"工具 {tool_name} 尚未按需加载；请先调用 tool_search(query=...) 或 tool_load(tool_names=[...])。"
            )
        block_reason = (
            None if unloaded_reason is not None else self._approval_block_reason(tool_name, args, approval_scope or {})
        )
        ctx = ToolCallContext(
            session_id=session_id,
            call_id=call_id,
            tool_name=tool_name,
            args=dict(args),
            user_message=self._turn_user_messages.get(session_id, ""),
        )
        if unloaded_reason is not None:
            res = {
                "ok": False,
                "verified": False,
                "verification_detail": unloaded_reason,
                "tool": tool_name,
                "error": unloaded_reason,
                "executed": False,
                "data": {"status": "tool_not_loaded"},
            }
        elif block_reason is not None:
            res = {
                "ok": False,
                "verified": False,
                "verification_detail": block_reason,
                "tool": tool_name,
                "error": block_reason,
                "executed": False,
                "data": {"status": "awaiting_user_confirmation"},
            }
        else:
            res = self.registry.execute(tool_name, args, context=ctx)
        # A pre hook may have rewritten arguments; log the effective (redacted) values.
        logged_args = _redact_sensitive(dict(ctx.args))
        self.log_store.append(
            session_id, "copilot/tool_call", {"tool": tool_name, "args": logged_args, "call_id": call_id}
        )
        self._apply_tool_discovery_result(session_id, tool_name, res)
        observation = self._format_observation(res)
        # Persist both the raw result (audit / UI) and the exact model-facing
        # observation, linked to the assistant tool call by call_id.
        self.log_store.append(
            session_id,
            "copilot/tool_result",
            {
                "call_id": call_id,
                "tool": tool_name,
                "args": logged_args,
                "result": res,
                "observation": observation,
            },
        )
        executed = bool(res.get("executed", False))
        evidence = {
            "call_id": call_id,
            "tool": tool_name,
            "executed": executed,
            "args_digest": _stable_digest(logged_args),
            "result_digest": _stable_digest(res),
        }
        trace = {
            "call_id": call_id,
            "tool": tool_name,
            "args": logged_args,
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified", res.get("ok"))),
            "executed": executed,
            "verification_detail": str(res.get("verification_detail") or ""),
            "summary": summarize_tool_result(res),
            "data": res.get("data"),
            "error": res.get("error"),
            "evidence": evidence,
            "raw": res,
        }
        traces.append(trace)
        public = {k: v for k, v in trace.items() if k != "raw"}
        return res, public

    def _compact_for_overflow(
        self, session_id: str, runtime_context: Sequence[RuntimeContextItem]
    ) -> list[dict[str, Any]] | None:
        """Compact after provider-confirmed overflow and return the refreshed projection."""
        result = self.compaction.compact_if_needed(session_id, trigger="context-overflow")
        if result is None:
            return None
        # The summary may have covered the user runtime snapshot; restore current
        # facts after compaction (same rule as normal assembly).
        self.assembler.refresh_runtime_context(session_id, extra_runtime_context=runtime_context)
        self.assembler.refresh_request_budget(session_id)
        return project_derived_history(self.log_store.read_events(session_id))

    def _complete_with_overflow_retry(
        self,
        session_id: str,
        system_prompt: str,
        derived: list[dict[str, Any]],
        runtime_context: Sequence[RuntimeContextItem],
    ) -> tuple[Any, list[dict[str, Any]]]:
        catalog = self.registry.catalog_text(self._exposed_tool_names(session_id))
        prompt = self._build_loop_prompt(derived, catalog)
        try:
            return self.model.complete(system=system_prompt, prompt=prompt, temperature=0.1), derived
        except (ModelUnavailable, RuntimeError, ValueError) as exc:
            if not _is_overflow_error(exc):
                raise
            refreshed = self._compact_for_overflow(session_id, runtime_context)
            if refreshed is None:
                raise
            retry_prompt = self._build_loop_prompt(refreshed, catalog)
            return self.model.complete(system=system_prompt, prompt=retry_prompt, temperature=0.1), refreshed

    def _run_native_loop(
        self,
        model: ToolCallingModelPort,
        session_id: str,
        system_prompt: str,
        runtime_context: Sequence[RuntimeContextItem],
        traces: list[dict[str, Any]],
        approval_scope: Mapping[str, str],
    ) -> Iterator[dict[str, Any]]:
        for _ in range(self.max_steps):
            tools_schema = self.registry.to_openai_tools(self._exposed_tool_names(session_id))
            # Rebuild from the append-only log on every step. Tool calls and
            # results are now first-class model messages, so an overflow retry
            # cannot lose the current turn's evidence.
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system_prompt},
                *project_derived_history(self.log_store.read_events(session_id)),
            ]
            try:
                reply = model.complete_messages(messages=messages, tools=tools_schema, temperature=0.1)
            except (ModelUnavailable, RuntimeError, ValueError) as exc:
                if not _is_overflow_error(exc):
                    raise
                refreshed = self._compact_for_overflow(session_id, runtime_context)
                if refreshed is None:
                    raise
                messages = [{"role": "system", "content": system_prompt}, *refreshed]
                reply = model.complete_messages(messages=messages, tools=tools_schema, temperature=0.1)
            if not reply.tool_calls:
                raw_text = (reply.text or "").strip()
                action_obj = _extract_json_action(raw_text)
                if action_obj and action_obj.get("action") == "final":
                    raw_text = str(action_obj.get("reply") or "").strip()
                yield {"event": "_reply", "data": {"reply": raw_text or "已完成。"}}
                return
            parsed_calls: list[tuple[Any, dict[str, Any]]] = []
            for tc in reply.tool_calls:
                try:
                    parsed_args = json.loads(tc.arguments) if tc.arguments else {}
                    args = dict(parsed_args) if isinstance(parsed_args, Mapping) else {}
                except ValueError:
                    args = {}
                parsed_calls.append((tc, args))
            # Persist the assistant tool-call message before executing anything:
            # a later overflow/failure must still leave a paired transcript.
            self.log_store.append(
                session_id,
                "turn/assistant_tool_calls",
                {
                    "content": reply.text or "",
                    "tool_calls": [
                        {"id": tc.id, "name": tc.name, "arguments": _redact_arguments_json(tc.arguments)}
                        for tc, _args in parsed_calls
                    ],
                },
            )
            for tc, args in parsed_calls:
                yield {"event": "tool_start", "data": {"tool": tc.name, "args": _redact_sensitive(args)}}
                _res, public = self._record_tool_exec(
                    session_id, tc.name, args, traces, call_id=tc.id, approval_scope=approval_scope
                )
                yield {"event": "tool_end", "data": public}
        yield {"event": "_reply", "data": {"reply": "已达到单轮最大工具调用步数，请根据以上执行结果继续提问。"}}

    def _run_json_loop(
        self,
        session_id: str,
        system_prompt: str,
        derived: list[dict[str, Any]],
        traces: list[dict[str, Any]],
        runtime_context: Sequence[RuntimeContextItem],
        approval_scope: Mapping[str, str],
    ) -> Iterator[dict[str, Any]]:
        cur_derived = derived
        for _ in range(self.max_steps):
            try:
                reply, cur_derived = self._complete_with_overflow_retry(
                    session_id, system_prompt, cur_derived, runtime_context
                )
            except (ModelUnavailable, RuntimeError, ValueError) as exc:
                yield {"event": "_reply", "data": {"reply": f"模型调用失败：{exc}"}}
                return
            action_obj = _extract_json_action(reply.text or "")
            if action_obj is None:
                yield {"event": "_reply", "data": {"reply": (reply.text or "").strip() or "模型未返回有效内容。"}}
                return
            if action_obj.get("action") == "final":
                yield {"event": "_reply", "data": {"reply": str(action_obj.get("reply") or "").strip() or "已完成。"}}
                return
            if action_obj.get("action") == "call_tool":
                tool_name = str(action_obj.get("tool") or "").strip()
                raw_args = action_obj.get("args")
                args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, Mapping) else {}
                call_id = f"json_{uuid.uuid4().hex[:12]}"
                self.log_store.append(
                    session_id,
                    "turn/assistant_tool_calls",
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": call_id,
                                "name": tool_name or "unknown_tool",
                                "arguments": _redact_arguments_json(
                                    json.dumps(args, ensure_ascii=False, separators=(",", ":"))
                                ),
                            }
                        ],
                    },
                )
                yield {"event": "tool_start", "data": {"tool": tool_name, "args": _redact_sensitive(args)}}
                _res, public = self._record_tool_exec(
                    session_id, tool_name, args, traces, call_id=call_id, approval_scope=approval_scope
                )
                yield {"event": "tool_end", "data": public}
                cur_derived = project_derived_history(self.log_store.read_events(session_id))
                continue
            yield {"event": "_reply", "data": {"reply": (reply.text or "").strip() or "已完成。"}}
            return
        yield {"event": "_reply", "data": {"reply": "已达到单轮最大工具调用步数，请根据以上执行结果继续提问。"}}

    def stream_message(self, session_id: str, content: str) -> Iterator[dict[str, Any]]:
        """流式执行一轮对话，依次产出 status / tool_start / tool_end / delta / done 事件。"""
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("消息内容不能为空")
        events = self.log_store.read_events(session_id)
        latest_meta = next((e for e in reversed(events) if e.kind == "copilot/meta"), None)
        cur_title = str((latest_meta.payload if latest_meta else {}).get("title") or "").strip()
        if not cur_title or cur_title == "新对话":
            self.log_store.append(session_id, "copilot/meta", {"title": _derive_session_title(cleaned)})
        self.log_store.append(session_id, "turn/user", {"content": cleaned})
        self._turn_user_messages[session_id] = cleaned
        self._prepare_tool_loading(session_id, cleaned)
        approval_scope = self._approval_scope(session_id, cleaned)

        use_native = isinstance(self.model, ToolCallingModelPort)
        yield {"event": "status", "data": {"message": "正在装配上下文并分析意图..."}}
        extra: list[PromptSection] = [
            PromptSection(
                name="role:copilot", order=100, template=self._role_prompt(native=use_native), interpolate=False
            )
        ]
        extra_runtime: list[RuntimeContextItem] = []
        if offline := self.registry.mcp_offline_summary():
            extra_runtime.append(
                RuntimeContextItem(
                    name="context:mcp_offline",
                    order=2100,
                    text=(
                        "当前离线扩展服务（若涉及这些能力，请用通俗中文提示其原因并建议前往"
                        f"「工具与凭据 → MCP 连接」启动或重试）：{offline}"
                    ),
                )
            )
        initial_tool_names = self._exposed_tool_names(session_id)
        tool_tokens_est = (
            estimate_tokens(json.dumps(self.registry.to_openai_tools(initial_tool_names), ensure_ascii=False))
            if use_native
            else 0
        )
        assembled = assemble_context_for(
            self.assembler,
            session_id=session_id,
            purpose="copilot_chat",
            extra_sections=extra,
            extra_runtime_context=extra_runtime,
            request_extra_tokens_est=tool_tokens_est,
        )

        traces: list[dict[str, Any]] = []
        raw_reply = ""
        if isinstance(self.model, NoModel):
            raw_reply = "当前尚未配置可用的 BYO-LLM 模型，请先前往「工具与凭据」配置并设为默认模型。"
        else:
            try:
                gen = (
                    self._run_native_loop(
                        self.model,
                        session_id,
                        assembled.system_prompt,
                        extra_runtime,
                        traces,
                        approval_scope,
                    )
                    if isinstance(self.model, ToolCallingModelPort)
                    else self._run_json_loop(
                        session_id,
                        assembled.system_prompt,
                        assembled.derived_messages,
                        traces,
                        extra_runtime,
                        approval_scope,
                    )
                )
                for ev in gen:
                    if ev["event"] == "_reply":
                        raw_reply = str(ev["data"].get("reply") or "")
                    else:
                        yield ev
            except (ModelCallFailed, ModelUnavailable, RuntimeError, ValueError) as exc:
                if use_native and not traces:
                    for ev in self._run_json_loop(
                        session_id,
                        assembled.system_prompt,
                        assembled.derived_messages,
                        traces,
                        extra_runtime,
                        approval_scope,
                    ):
                        if ev["event"] == "_reply":
                            raw_reply = str(ev["data"].get("reply") or "")
                        else:
                            yield ev
                else:
                    raw_reply = f"模型调用失败：{exc}"

        guarded_reply, verification = guard_final_reply(raw_reply, traces, user_message=cleaned)
        public_traces = [{k: v for k, v in t.items() if k != "raw"} for t in traces]
        self.log_store.append(session_id, "turn/assistant", {"content": guarded_reply, "tool_calls": public_traces})

        for i in range(0, len(guarded_reply), 48):
            yield {"event": "delta", "data": {"text": guarded_reply[i : i + 48]}}

        yield {
            "event": "done",
            "data": {
                "session_id": session_id,
                "reply": guarded_reply,
                "tool_calls": public_traces,
                "evidence": [trace.get("evidence") for trace in public_traces if trace.get("evidence")],
                "verification": verification,
                "context": self.assembler.inspect_session(session_id),
            },
        }

    def send_message(self, session_id: str, content: str) -> dict[str, Any]:
        done_payload: dict[str, Any] = {}
        for ev in self.stream_message(session_id, content):
            if ev["event"] == "done":
                done_payload = dict(ev["data"])
        return done_payload
