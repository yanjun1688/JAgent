"""CodeRunner 有界“写-跑-修”临时沙箱执行引擎。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ...contracts import canonical_json
from ...harness.artifacts import ArtifactStore
from ...harness.cancellation import current_cancel_event, is_cancelled
from ...llm_text import clip, dump, parse_json_object, untrusted_block
from ...model import ModelCallFailed
from ...ports import ModelPort, ModelReply, ModelUnavailable, ToolCall, ToolCallingModelPort
from .contracts import CodeRunResult, CodeRunStatus, CodeRunTask, ExecObservation
from .env import EnvError, ExecutionEnv, LocalEphemeralEnv, PathEscapedError
from .tools import CODERUNNER_TOOLS
from .workspace import is_reserved_sandbox_path

EnvFactory = Callable[[], ExecutionEnv]

_SYSTEM_PROMPT = """你是 JAgent 的临时沙箱代码执行器（CodeRunner）。
你的职责是编写 Python 脚本完成任务，并利用沙箱执行反馈自我修复直到得到可靠结果。

工作区约定：
1. 完整输入数据已放在相对路径 `inputs/inputs.json`，请用 Python 或 `read_file` 读取，不要凭空估算数字。
2. 会话工作区已有的可见文件会作为副本放进沙箱根目录，并在用户提示中列出相对路径；可直接读取。
3. 请把结构化最终结果写入 `outputs/result.json`（JSON 对象），其他文件产物也放在 `outputs/` 下。
4. 优先使用原生工具（`list_files` / `read_file` / `write_file` / `run_python` / `finish`）完成任务；
   仅在模型不支持工具调用时，才回退输出 `{"action":"run"|"finish",...}` JSON。
"""

_MIME_MAP = {
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


@dataclass
class _RunSession:
    task: CodeRunTask
    deadline: float
    turns: int = 0
    execs: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    last_obs: ExecObservation | None = None
    feedback: str = ""
    cancel: threading.Event | None = None
    seeded_files: tuple[str, ...] = ()
    messages: list[dict[str, Any]] = field(default_factory=list)
    journal: list[dict[str, Any]] = field(default_factory=list)

    def record(self, kind: str, **fields: Any) -> None:
        self.journal.append({"seq": len(self.journal) + 1, "kind": kind, **fields})


class CodeRunner:
    """有界“写-跑-修”临时沙箱执行引擎。"""

    def __init__(
        self,
        model: ModelPort,
        artifacts: ArtifactStore,
        *,
        env_factory: EnvFactory = LocalEphemeralEnv,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._artifacts = artifacts
        self._env_factory = env_factory
        self._clock = clock

    def run(
        self,
        task: CodeRunTask,
        *,
        cancel: threading.Event | None = None,
        seed_files: Mapping[str, bytes] | None = None,
    ) -> CodeRunResult:
        task.validate()
        effective_cancel = cancel if cancel is not None else current_cancel_event()
        session = _RunSession(
            task=task,
            deadline=self._clock() + float(task.budget.max_wall_s),
            cancel=effective_cancel,
        )
        session.record("task_started", goal=task.goal, budget=task.budget.to_dict())
        try:
            env = self._env_factory()
        except EnvError as exc:
            session.record("env_init_failed", error=str(exc))
            return self._build_result(session, CodeRunStatus.ERROR, unresolved=(f"env_error:{exc}",))

        try:
            env.write_file("inputs/inputs.json", canonical_json(task.inputs))
            session.seeded_files = _seed_environment(env, seed_files or {})
            if session.seeded_files:
                session.record("workspace_seeded", files=list(session.seeded_files))
            session.messages = [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": _build_prompt(session)},
            ]
            return self._loop(env, session)
        except (ModelUnavailable, ModelCallFailed) as exc:
            session.record("model_error", error=str(exc))
            return self._build_result(session, CodeRunStatus.ERROR, unresolved=(f"model_error:{exc}",))
        except EnvError as exc:
            session.record("env_error", error=str(exc))
            return self._build_result(session, CodeRunStatus.ERROR, unresolved=(f"env_error:{exc}",))
        finally:
            env.destroy()

    def _loop(self, env: ExecutionEnv, session: _RunSession) -> CodeRunResult:
        while True:
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)
            budget_issue = _pre_turn_budget_issue(session, self._clock())
            if budget_issue is not None:
                session.record("budget_exhausted", reason=budget_issue)
                return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=(budget_issue,))

            session.turns += 1
            reply = self._call_model(session)
            session.tokens_in += max(0, int(getattr(reply, "tokens_in", 0) or 0))
            session.tokens_out += max(0, int(getattr(reply, "tokens_out", 0) or 0))
            session.record("turn", turn=session.turns, tokens_in=session.tokens_in, tokens_out=session.tokens_out)
            if is_cancelled(session.cancel):
                return self._cancelled_result(session)

            post_issue = _post_llm_budget_issue(session, self._clock())
            if post_issue is not None:
                session.record("budget_exhausted", reason=post_issue)
                return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=(post_issue,))

            tool_calls = tuple(getattr(reply, "tool_calls", ()) or ())
            if tool_calls:
                outcome = self._handle_tool_calls(env, session, reply, tool_calls)
            else:
                outcome = self._dispatch_reply(env, session, str(getattr(reply, "text", "") or ""))
                if outcome is None:
                    session.messages.append({"role": "assistant", "content": str(getattr(reply, "text", "") or "")})
                    session.messages.append({"role": "user", "content": session.feedback})
            if outcome is not None:
                return outcome

    def _call_model(self, session: _RunSession) -> ModelReply:
        if isinstance(self._model, ToolCallingModelPort):
            return self._model.complete_messages(
                messages=session.messages,
                tools=CODERUNNER_TOOLS,
                temperature=0.0,
            )
        return self._model.complete(system=_SYSTEM_PROMPT, prompt=_build_prompt(session), temperature=0.0)

    def _handle_tool_calls(
        self,
        env: ExecutionEnv,
        session: _RunSession,
        reply: ModelReply,
        tool_calls: tuple[ToolCall, ...],
    ) -> CodeRunResult | None:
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

        for tc in tool_calls:
            tool_msg, terminal = self._dispatch_one_tool_call(env, session, tc)
            session.messages.append({"role": "tool", "tool_call_id": tc.id, "content": tool_msg})
            if terminal is not None:
                return terminal
        return None

    def _dispatch_one_tool_call(
        self,
        env: ExecutionEnv,
        session: _RunSession,
        tc: ToolCall,
    ) -> tuple[str, CodeRunResult | None]:
        try:
            args = json.loads(tc.arguments or "{}")
        except ValueError as exc:
            session.record("invalid_tool_args", tool=tc.name, error=str(exc))
            return f"参数不是合法 JSON：{exc}", None
        if not isinstance(args, dict):
            return "工具参数必须是 JSON 对象。", None

        if tc.name == "list_files":
            return json.dumps(list(env.list_files()), ensure_ascii=False), None
        if tc.name == "read_file":
            return self._tool_read_file(env, session, args), None
        if tc.name == "write_file":
            return self._tool_write_file(env, session, args), None
        if tc.name == "run_python":
            return self._tool_run_python(env, session, args)
        if tc.name == "finish":
            terminal = self._handle_finish(env, session, args)
            if terminal is not None:
                return "ok", terminal
            return session.feedback, None
        return f"未知工具 {tc.name!r}，只支持 list_files / read_file / write_file / run_python / finish。", None

    def _tool_read_file(self, env: ExecutionEnv, session: _RunSession, args: dict[str, Any]) -> str:
        rel_path = str(args.get("path") or "").replace("\\", "/").strip()
        if not rel_path:
            return "path 不能为空。"
        try:
            raw = env.read_output(rel_path, max_bytes=min(32_000, session.task.budget.max_output_bytes))
        except (EnvError, OSError) as exc:
            return f"读取失败：{exc}"
        return clip(raw.decode("utf-8", errors="replace"), 8_000)

    def _tool_write_file(self, env: ExecutionEnv, session: _RunSession, args: dict[str, Any]) -> str:
        rel_path = str(args.get("path") or "").replace("\\", "/").strip()
        content = args.get("content")
        if not rel_path or not isinstance(content, str):
            return "write_file 需要非空 path 与字符串 content。"
        if is_reserved_sandbox_path(rel_path):
            session.record("path_rejected", script_path=rel_path)
            return f"禁止写入保留目录 {rel_path!r}，请放在工作区根目录或 src/ 下。"
        try:
            written = env.write_file(rel_path, content)
        except EnvError as exc:
            session.record("path_rejected", script_path=rel_path, error=str(exc))
            return f"写入失败：{exc}"
        return f"已写入 {written}（{len(content.encode('utf-8'))} bytes）"

    def _tool_run_python(
        self,
        env: ExecutionEnv,
        session: _RunSession,
        args: dict[str, Any],
    ) -> tuple[str, CodeRunResult | None]:
        script_path = str(args.get("script_path") or "main.py").replace("\\", "/").strip()
        code = args.get("code")
        if isinstance(code, str) and code.strip():
            terminal = self._handle_run(env, session, args)
            return ("ok" if terminal is not None else session.feedback), terminal
        if not script_path:
            return "script_path 不能为空。", None
        if is_reserved_sandbox_path(script_path):
            return f"禁止执行保留目录脚本 {script_path!r}。", None
        if session.execs >= session.task.budget.max_execs:
            reason = "budget_exhausted:max_execs"
            session.record("budget_exhausted", reason=reason)
            return reason, self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=(reason,))
        remaining_s = session.deadline - self._clock()
        if remaining_s <= 0.0:
            session.record("budget_exhausted", reason="budget_exhausted:max_wall_s")
            return "timeout", self._build_result(
                session, CodeRunStatus.UNRESOLVED, unresolved=("budget_exhausted:max_wall_s",)
            )
        raw_args = args.get("args")
        cli_args = [str(x) for x in raw_args] if isinstance(raw_args, list) else []
        try:
            obs = env.run_python(
                script_path,
                args=cli_args,
                timeout_s=min(float(session.task.budget.exec_timeout_s), remaining_s),
                cancel=session.cancel,
            )
        except EnvError as exc:
            return f"执行失败：{exc}", None
        session.execs += 1
        session.last_obs = obs
        session.record("exec", **obs.to_dict())
        if is_cancelled(session.cancel):
            return "cancelled", self._cancelled_result(session)
        if args.get("final") is True and obs.exit_code == 0 and not obs.timed_out:
            return "ok", self._finalize_completed(env, session, str(args.get("answer") or "").strip())
        return _format_obs_feedback(obs), None

    def _dispatch_reply(self, env: ExecutionEnv, session: _RunSession, raw_text: str) -> CodeRunResult | None:
        data = parse_json_object(raw_text, prefer_keys=("action",))
        if data is None:
            session.record("invalid_model_output", raw=clip(raw_text, 400))
            session.feedback = "输出必须是包含 action 字段的合法 JSON 对象，请重试。"
            return None
        action = str(data.get("action") or "").strip().lower()
        if action == "finish":
            return self._handle_finish(env, session, data)
        if action == "run":
            return self._handle_run(env, session, data)
        session.record("unknown_action", action=action)
        session.feedback = f"未知 action {action!r}，只支持 'run' 或 'finish'。"
        return None

    def _handle_finish(self, env: ExecutionEnv, session: _RunSession, data: dict[str, Any]) -> CodeRunResult | None:
        obs = session.last_obs
        if obs is None or obs.exit_code != 0 or obs.timed_out:
            session.record("finish_rejected", reason="last_exec_not_passed")
            session.feedback = "尚未有成功执行的脚本（需最近一次 exit_code == 0 且未超时），不能 finish。"
            return None
        answer = str(data.get("answer") or "").strip()
        session.record("finish", answer=clip(answer, 400))
        return self._finalize_completed(env, session, answer)

    def _handle_run(self, env: ExecutionEnv, session: _RunSession, data: dict[str, Any]) -> CodeRunResult | None:
        budget = session.task.budget
        if session.execs >= budget.max_execs:
            reason = "budget_exhausted:max_execs"
            session.record("budget_exhausted", reason=reason)
            return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=(reason,))

        script_path = str(data.get("script_path") or "main.py").replace("\\", "/").strip()
        code = data.get("code")
        if not isinstance(code, str) or not code.strip():
            session.record("invalid_run_args", reason="empty_code")
            session.feedback = "action='run' 必须提供非空字符串 code。"
            return None
        if is_reserved_sandbox_path(script_path):
            session.record("path_rejected", script_path=script_path)
            session.feedback = f"禁止将脚本写入保留目录 {script_path!r}，请放在工作区根目录或 src/ 下。"
            return None

        try:
            rel_path = env.write_file(script_path, code)
        except PathEscapedError as exc:
            session.record("path_rejected", script_path=script_path, error=str(exc))
            session.feedback = f"脚本路径非法：{exc}"
            return None

        remaining_s = session.deadline - self._clock()
        if remaining_s <= 0.0:
            session.record("budget_exhausted", reason="budget_exhausted:max_wall_s")
            return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=("budget_exhausted:max_wall_s",))

        if is_cancelled(session.cancel):
            return self._cancelled_result(session)
        timeout_s = min(float(budget.exec_timeout_s), remaining_s)
        raw_args = data.get("args")
        cli_args = [str(x) for x in raw_args] if isinstance(raw_args, list) else []
        try:
            obs = env.run_python(rel_path, args=cli_args, timeout_s=timeout_s, cancel=session.cancel)
        except (EnvError, ValueError) as exc:
            session.feedback = f"执行失败：{exc}"
            return None
        session.execs += 1
        session.last_obs = obs
        session.record("exec", **obs.to_dict())
        if is_cancelled(session.cancel):
            return self._cancelled_result(session)

        if obs.timed_out and self._clock() >= session.deadline:
            session.record("budget_exhausted", reason="budget_exhausted:max_wall_s")
            return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=("budget_exhausted:max_wall_s",))

        if data.get("final") is True and obs.exit_code == 0 and not obs.timed_out:
            return self._finalize_completed(env, session, str(data.get("answer") or "").strip())

        session.feedback = _format_obs_feedback(obs)
        return None

    def _cancelled_result(self, session: _RunSession) -> CodeRunResult:
        session.record("cancelled")
        return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=("cancelled",))

    def _finalize_completed(self, env: ExecutionEnv, session: _RunSession, answer: str) -> CodeRunResult:
        output_data, artifact_ids, output_files, issue = self._collect_outputs(
            env, session.task.budget.max_output_bytes
        )
        if issue is not None:
            session.record("finalize_downgraded", reason=issue)
            return self._build_result(session, CodeRunStatus.UNRESOLVED, unresolved=(issue,))
        return self._build_result(
            session,
            CodeRunStatus.COMPLETED,
            answer=answer,
            output_data=output_data,
            output_artifacts=artifact_ids,
            output_files=output_files,
        )

    def _collect_outputs(
        self,
        env: ExecutionEnv,
        max_output_bytes: int,
    ) -> tuple[dict[str, Any], tuple[str, ...], dict[str, str], str | None]:
        output_files = [path for path in env.list_files() if path.startswith("outputs/")]
        total_bytes = 0
        artifact_ids: list[str] = []
        output_map: dict[str, str] = {}
        output_data: dict[str, Any] = {}
        for path in output_files:
            remaining = max_output_bytes - total_bytes
            if remaining < 1:
                return {}, (), {}, "budget_exhausted:max_output_bytes"
            try:
                raw = env.read_output(path, max_bytes=remaining)
            except EnvError:
                return {}, (), {}, "budget_exhausted:max_output_bytes"
            total_bytes += len(raw)
            ref = self._artifacts.put_bytes(raw, mime=guess_mime(path))
            output_map[path] = ref.artifact_id
            if ref.artifact_id not in artifact_ids:
                artifact_ids.append(ref.artifact_id)
            if path == "outputs/result.json":
                parsed = _parse_result_json(raw)
                if parsed is None:
                    return {}, (), {}, "invalid_result_json"
                output_data = parsed
        return output_data, tuple(artifact_ids), output_map, None

    def _build_result(
        self,
        session: _RunSession,
        status: CodeRunStatus,
        *,
        answer: str = "",
        output_data: dict[str, Any] | None = None,
        output_artifacts: tuple[str, ...] = (),
        output_files: dict[str, str] | None = None,
        unresolved: tuple[str, ...] = (),
    ) -> CodeRunResult:
        journal_text = "\n".join(canonical_json(item) for item in session.journal)
        journal_id = self._artifacts.put_text(journal_text, mime="application/x-ndjson").artifact_id
        result = CodeRunResult(
            status=status,
            answer=answer,
            output_data=output_data or {},
            output_artifacts=output_artifacts,
            output_files=output_files or {},
            turns=session.turns,
            execs=session.execs,
            tokens_in=session.tokens_in,
            tokens_out=session.tokens_out,
            journal_artifact=journal_id,
            unresolved=unresolved,
        )
        result.validate()
        return result


def _pre_turn_budget_issue(session: _RunSession, now: float) -> str | None:
    budget = session.task.budget
    if now >= session.deadline:
        return "budget_exhausted:max_wall_s"
    if session.tokens_in + session.tokens_out > budget.max_tokens:
        return "budget_exhausted:max_tokens"
    if session.turns >= budget.max_turns:
        return "budget_exhausted:max_turns"
    return None


def _post_llm_budget_issue(session: _RunSession, now: float) -> str | None:
    if session.tokens_in + session.tokens_out > session.task.budget.max_tokens:
        return "budget_exhausted:max_tokens"
    if now >= session.deadline:
        return "budget_exhausted:max_wall_s"
    return None


def _seed_environment(env: ExecutionEnv, seed_files: Mapping[str, bytes]) -> tuple[str, ...]:
    seeded: list[str] = []
    for rel_path in sorted(seed_files):
        if is_reserved_sandbox_path(rel_path):
            raise EnvError(f"seed path is reserved in sandbox: {rel_path!r}")
        content = seed_files[rel_path]
        if not isinstance(content, (bytes, bytearray)):
            raise EnvError(f"seed content for {rel_path!r} must be bytes")
        seeded.append(env.write_file(rel_path, bytes(content)))
    return tuple(seeded)


def _build_prompt(session: _RunSession) -> str:
    budget = session.task.budget
    lines = [
        f"任务目标：{session.task.goal}",
        f"预算进度：turns={session.turns}/{budget.max_turns}, execs={session.execs}/{budget.max_execs}",
    ]
    preview = clip(dump(session.task.inputs), 2000)
    lines.extend(
        untrusted_block(
            "## 输入摘要（完整数据在 inputs/inputs.json）",
            preview.splitlines(),
            tag="inputs-preview",
            payload=preview,
        )
    )
    if session.seeded_files:
        manifest = "\n".join(session.seeded_files)
        lines.extend(
            untrusted_block(
                "## 沙箱内已有工作区文件（会话工作区的只读快照副本）",
                manifest.splitlines(),
                tag="workspace-files",
                payload=manifest,
            )
        )
    if session.feedback:
        lines.extend(
            untrusted_block(
                "## 上一轮反馈",
                session.feedback.splitlines(),
                tag="exec-feedback",
                payload=session.feedback,
            )
        )
    return "\n".join(lines)


def _format_obs_feedback(obs: ExecObservation) -> str:
    parts = [
        f"script={obs.script_path} exit_code={obs.exit_code} timed_out={obs.timed_out} duration_ms={obs.duration_ms}",
        f"output_files={list(obs.output_files)}",
    ]
    if obs.stdout:
        parts.append("stdout:\n" + clip(obs.stdout, 4000))
    if obs.stderr:
        parts.append("stderr:\n" + clip(obs.stderr, 4000))
    return "\n".join(parts)


def _parse_result_json(raw: bytes) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return None
        canonical_json(parsed)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return parsed


def guess_mime(path: str) -> str:
    lower = path.lower()
    for suffix, mime in _MIME_MAP.items():
        if lower.endswith(suffix):
            return mime
    return "application/octet-stream"
