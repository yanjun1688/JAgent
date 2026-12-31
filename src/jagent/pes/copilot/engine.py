"""DSH 驱动的自然语言 AI Copilot 调度引擎（支持后置验真、Stop Guard、原生 Function Calling 与 SSE 流式）。"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..context.assembler import ContextAssembler, assemble_context_for
from ..context.compaction import CompactionService, project_derived_history
from ..context.log_store import ContextLogStore
from ..context.models import PromptSection, utc_now
from ..model import ModelCallFailed
from ..ports import ModelPort, ModelUnavailable, NoModel, ToolCallingModelPort
from .tools import CopilotToolRegistry, summarize_tool_result

_UNGROUNDED_CLAIM_RE = re.compile(
    r"已(?:经)?(?:为您|帮你|帮您)?(?:重启|部署|删除|修改|写入|创建|执行|修复|解决|完成(?:了)?(?:重启|部署|删除|修改|写入|创建|操作))"
)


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
    return any(k in msg for k in ("context", "token", "too long", "maximum", "overflow"))


def guard_final_reply(reply: str, traces: Sequence[Mapping[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Stop / Completion Guard：出口核验本轮工具证据，防止把未做/待审/失败说成已完成。"""
    text = (reply or "").strip() or "已完成。"
    if not traces:
        if _UNGROUNDED_CLAIM_RE.search(text):
            note = "[系统核验] 本轮未调用任何业务工具，以上仅为文本说明，未产生实际变更。"
            return f"{text}\n\n{note}", {"grounded": False, "status": "ungrounded_claim"}
        return text, {"grounded": True, "status": "no_tools"}

    awaiting = [
        str(t.get("tool") or "")
        for t in traces
        if isinstance(t.get("data"), Mapping) and t["data"].get("status") == "awaiting_approval"
    ]
    if awaiting:
        note = f"[系统核验] 存在待人工审批的高危操作（{', '.join(awaiting)}），尚未实际执行，请在卡片中确认或拒绝。"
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
        max_steps: int = 6,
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

    def _role_prompt(self, *, native: bool = False) -> str:
        base = (
            "你是 JAgent 工程平台总控 AI Copilot，负责通过工具编排帮用户完成 API 测试、AIOps 运维与工作区文件操作。\n"
            "可用工具目录如下（严禁编造目录外工具名）：\n"
            f"{self.registry.catalog_text()}\n\n"
            "规则：优先只读探测，再按需执行；若工具返回 awaiting_approval 或 failed，请如实告知用户。"
        )
        if native:
            return base + "\n请直接通过工具调用完成操作，并在最后直接用清晰自然的中文回复用户（不要包裹 JSON）。"
        return (
            base + "\n若使用文本模式输出决策，每一步必须严格输出一个 JSON 对象：\n"
            '1) 调用工具：{"action": "call_tool", "tool": "工具名", "args": {...}}\n'
            '2) 给出最终答复：{"action": "final", "reply": "面向用户的清晰中文答复"}'
        )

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

    def _build_loop_prompt(self, derived: list[dict[str, str]], traces: list[dict[str, Any]]) -> str:
        history_lines = [f"[{m['role']}] {m['content']}" for m in derived]
        obs_lines = [
            f"- 工具 {t['tool']}({json.dumps(t['args'], ensure_ascii=False)}) => {self._format_observation(t['raw'])}"
            for t in traces
        ]
        parts = ["历史对话：\n" + "\n".join(history_lines)]
        if obs_lines:
            parts.append("本轮已执行工具观测结果：\n" + "\n".join(obs_lines))
        parts.append("请输出下一步 JSON 决策（call_tool 或 final）：")
        return "\n\n".join(parts)

    def _record_tool_exec(
        self, session_id: str, tool_name: str, args: dict[str, Any], traces: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        self.log_store.append(session_id, "copilot/tool_call", {"tool": tool_name, "args": args})
        res = self.registry.execute(tool_name, args)
        self.log_store.append(session_id, "copilot/tool_result", res)
        trace = {
            "tool": tool_name,
            "args": args,
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified", res.get("ok"))),
            "verification_detail": str(res.get("verification_detail") or ""),
            "summary": summarize_tool_result(res),
            "data": res.get("data"),
            "error": res.get("error"),
            "raw": res,
        }
        traces.append(trace)
        public = {k: v for k, v in trace.items() if k != "raw"}
        return res, public

    def _complete_with_overflow_retry(
        self, session_id: str, system_prompt: str, derived: list[dict[str, str]], traces: list[dict[str, Any]]
    ) -> tuple[Any, list[dict[str, str]]]:
        prompt = self._build_loop_prompt(derived, traces)
        try:
            return self.model.complete(system=system_prompt, prompt=prompt, temperature=0.1), derived
        except (ModelUnavailable, RuntimeError, ValueError) as exc:
            if not _is_overflow_error(exc):
                raise
            self.compaction.compact_if_needed(session_id, trigger="context-overflow")
            refreshed = project_derived_history(self.log_store.read_events(session_id))
            retry_prompt = self._build_loop_prompt(refreshed, traces)
            return self.model.complete(system=system_prompt, prompt=retry_prompt, temperature=0.1), refreshed

    def _run_native_loop(
        self,
        model: ToolCallingModelPort,
        session_id: str,
        system_prompt: str,
        derived: list[dict[str, str]],
        traces: list[dict[str, Any]],
    ) -> Iterator[dict[str, Any]]:
        tools_schema = self.registry.to_openai_tools()
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *derived]
        for _ in range(self.max_steps):
            try:
                reply = model.complete_messages(messages=messages, tools=tools_schema, temperature=0.1)
            except (ModelUnavailable, RuntimeError, ValueError) as exc:
                if _is_overflow_error(exc):
                    self.compaction.compact_if_needed(session_id, trigger="context-overflow")
                    refreshed = project_derived_history(self.log_store.read_events(session_id))
                    messages = [{"role": "system", "content": system_prompt}, *refreshed]
                    reply = model.complete_messages(messages=messages, tools=tools_schema, temperature=0.1)
                else:
                    raise
            if not reply.tool_calls:
                raw_text = (reply.text or "").strip()
                action_obj = _extract_json_action(raw_text)
                if action_obj and action_obj.get("action") == "final":
                    raw_text = str(action_obj.get("reply") or "").strip()
                yield {"event": "_reply", "data": {"reply": raw_text or "已完成。"}}
                return
            messages.append(
                {
                    "role": "assistant",
                    "content": reply.text or "",
                    "tool_calls": [
                        {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                        for tc in reply.tool_calls
                    ],
                }
            )
            for tc in reply.tool_calls:
                try:
                    parsed_args = json.loads(tc.arguments) if tc.arguments else {}
                    args = dict(parsed_args) if isinstance(parsed_args, Mapping) else {}
                except ValueError:
                    args = {}
                yield {"event": "tool_start", "data": {"tool": tc.name, "args": args}}
                res, public = self._record_tool_exec(session_id, tc.name, args, traces)
                yield {"event": "tool_end", "data": public}
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": self._format_observation(res)})
        yield {"event": "_reply", "data": {"reply": "已达到单轮最大工具调用步数，请根据以上执行结果继续提问。"}}

    def _run_json_loop(
        self,
        session_id: str,
        system_prompt: str,
        derived: list[dict[str, str]],
        traces: list[dict[str, Any]],
    ) -> Iterator[dict[str, Any]]:
        cur_derived = derived
        for _ in range(self.max_steps):
            try:
                reply, cur_derived = self._complete_with_overflow_retry(session_id, system_prompt, cur_derived, traces)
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
                yield {"event": "tool_start", "data": {"tool": tool_name, "args": args}}
                _res, public = self._record_tool_exec(session_id, tool_name, args, traces)
                yield {"event": "tool_end", "data": public}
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

        use_native = isinstance(self.model, ToolCallingModelPort)
        yield {"event": "status", "data": {"message": "正在装配上下文并分析意图..."}}
        extra: list[PromptSection] = [
            PromptSection(
                name="role:copilot", order=100, template=self._role_prompt(native=use_native), interpolate=False
            )
        ]
        if offline := self.registry.mcp_offline_summary():
            extra.append(
                PromptSection(
                    name="context:mcp_offline",
                    order=2100,
                    template=(
                        "当前离线扩展服务（若涉及这些能力，请用通俗中文提示其原因并建议前往"
                        f"「工具与凭据 → MCP 连接」启动或重试）：{offline}"
                    ),
                    is_dynamic=True,
                    interpolate=False,
                )
            )
        assembled = assemble_context_for(
            self.assembler,
            session_id=session_id,
            purpose="copilot_chat",
            extra_sections=extra,
        )

        traces: list[dict[str, Any]] = []
        raw_reply = ""
        if isinstance(self.model, NoModel):
            raw_reply = "当前尚未配置可用的 BYO-LLM 模型，请先前往「工具与凭据」配置并设为默认模型。"
        else:
            try:
                gen = (
                    self._run_native_loop(
                        self.model, session_id, assembled.system_prompt, assembled.derived_messages, traces
                    )
                    if isinstance(self.model, ToolCallingModelPort)
                    else self._run_json_loop(session_id, assembled.system_prompt, assembled.derived_messages, traces)
                )
                for ev in gen:
                    if ev["event"] == "_reply":
                        raw_reply = str(ev["data"].get("reply") or "")
                    else:
                        yield ev
            except (ModelCallFailed, ModelUnavailable, RuntimeError, ValueError) as exc:
                if use_native and not traces:
                    for ev in self._run_json_loop(
                        session_id, assembled.system_prompt, assembled.derived_messages, traces
                    ):
                        if ev["event"] == "_reply":
                            raw_reply = str(ev["data"].get("reply") or "")
                        else:
                            yield ev
                else:
                    raw_reply = f"模型调用失败：{exc}"

        guarded_reply, verification = guard_final_reply(raw_reply, traces)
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
