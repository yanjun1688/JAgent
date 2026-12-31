"""DSH 驱动的自然语言 AI Copilot 调度引擎。"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from ..context.assembler import ContextAssembler, assemble_context_for
from ..context.compaction import CompactionService, project_derived_history
from ..context.log_store import ContextLogStore
from ..context.models import PromptSection, utc_now
from ..ports import ModelPort, ModelUnavailable, NoModel
from .tools import CopilotToolRegistry, summarize_tool_result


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


class CopilotEngine:
    """多轮会话 + 有界 ReAct 工具调度 + DSH 持久化上下文。"""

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

    def _role_prompt(self) -> str:
        return (
            "你是 JAgent 工程平台总控 AI Copilot，负责通过工具编排帮用户完成 API 测试与 AIOps 运维任务。\n"
            "可用工具目录如下（严禁编造目录外工具名）：\n"
            f"{self.registry.catalog_text()}\n\n"
            "你每一步必须严格输出一个 JSON 对象，支持以下两种格式：\n"
            '1) 调用工具：{"action": "call_tool", "tool": "工具名", "args": {...}}\n'
            '2) 给出最终答复：{"action": "final", "reply": "面向用户的清晰中文答复"}\n'
            "规则：优先只读探测，再按需执行；若工具返回 awaiting_approval，请立即使用 final 告知用户审批。"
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
        return {
            **summary,
            "messages": messages,
            "context": self.assembler.inspect_session(session_id),
        }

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

    def _complete_with_overflow_retry(
        self, session_id: str, system_prompt: str, derived: list[dict[str, str]], traces: list[dict[str, Any]]
    ) -> tuple[Any, list[dict[str, str]]]:
        prompt = self._build_loop_prompt(derived, traces)
        try:
            return self.model.complete(system=system_prompt, prompt=prompt, temperature=0.1), derived
        except (ModelUnavailable, RuntimeError, ValueError) as exc:
            msg = str(exc).lower()
            if not any(k in msg for k in ("context", "token", "too long", "maximum", "overflow")):
                raise
            self.compaction.compact_if_needed(session_id, trigger="context-overflow")
            refreshed = project_derived_history(self.log_store.read_events(session_id))
            retry_prompt = self._build_loop_prompt(refreshed, traces)
            return self.model.complete(system=system_prompt, prompt=retry_prompt, temperature=0.1), refreshed

    def _run_react_loop(
        self, session_id: str, system_prompt: str, derived: list[dict[str, str]]
    ) -> tuple[str, list[dict[str, Any]]]:
        traces: list[dict[str, Any]] = []
        cur_derived = derived
        for _ in range(self.max_steps):
            try:
                reply, cur_derived = self._complete_with_overflow_retry(session_id, system_prompt, cur_derived, traces)
            except (ModelUnavailable, RuntimeError, ValueError) as exc:
                return f"模型调用失败：{exc}", traces
            action_obj = _extract_json_action(reply.text or "")
            if action_obj is None:
                return (reply.text or "").strip() or "模型未返回有效内容。", traces
            if action_obj.get("action") == "final":
                return str(action_obj.get("reply") or "").strip() or "已完成。", traces
            if action_obj.get("action") == "call_tool":
                tool_name = str(action_obj.get("tool") or "").strip()
                raw_args = action_obj.get("args")
                args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, Mapping) else {}
                self.log_store.append(session_id, "copilot/tool_call", {"tool": tool_name, "args": args})
                res = self.registry.execute(tool_name, args)
                self.log_store.append(session_id, "copilot/tool_result", res)
                traces.append(
                    {
                        "tool": tool_name,
                        "args": args,
                        "ok": bool(res.get("ok")),
                        "summary": summarize_tool_result(res),
                        "data": res.get("data"),
                        "error": res.get("error"),
                        "raw": res,
                    }
                )
                continue
            return (reply.text or "").strip() or "已完成。", traces
        return "已达到单轮最大工具调用步数，请根据以上执行结果继续提问。", traces

    def send_message(self, session_id: str, content: str) -> dict[str, Any]:
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("消息内容不能为空")
        events = self.log_store.read_events(session_id)
        latest_meta = next((e for e in reversed(events) if e.kind == "copilot/meta"), None)
        cur_title = str((latest_meta.payload if latest_meta else {}).get("title") or "").strip()
        if not cur_title or cur_title == "新对话":
            self.log_store.append(session_id, "copilot/meta", {"title": _derive_session_title(cleaned)})
        self.log_store.append(session_id, "turn/user", {"content": cleaned})

        assembled = assemble_context_for(
            self.assembler,
            session_id=session_id,
            purpose="copilot_chat",
            extra_sections=(
                PromptSection(name="role:copilot", order=100, template=self._role_prompt(), interpolate=False),
            ),
        )
        if isinstance(self.model, NoModel):
            reply_text = "当前尚未配置可用的 BYO-LLM 模型，请先前往「工具与凭据」配置并设为默认模型。"
            traces: list[dict[str, Any]] = []
        else:
            reply_text, traces = self._run_react_loop(session_id, assembled.system_prompt, assembled.derived_messages)

        public_traces = [{k: v for k, v in t.items() if k != "raw"} for t in traces]
        self.log_store.append(session_id, "turn/assistant", {"content": reply_text, "tool_calls": public_traces})
        return {
            "session_id": session_id,
            "reply": reply_text,
            "tool_calls": public_traces,
            "context": self.assembler.inspect_session(session_id),
        }
