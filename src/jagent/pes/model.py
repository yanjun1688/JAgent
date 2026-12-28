"""PES 模型适配层。

`pes/` 只认 `ModelPort`（见 `ports.py`）；这个文件是整条链路里**唯一**
知道 HTTP、密钥和模型名的地方。

- `OpenAICompatibleModel`：真实网络调用，OpenAI `chat/completions` 协议，只用 httpx。
- `ScriptedModel`：测试替身，可脚本化、可断言。

失败语义只有两类，不要混：

- `ModelUnavailable`：根本没接模型，或当前处于重放（不该调用）。
- `ModelCallFailed`：接了模型、这次调用坏了（网络 / HTTP 非 2xx / 响应结构不对）。

配置（`from_env`）优先读 `JAGENT_LLM_*`；没有就回退仓库 `.env` 实际使用的
`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_NAME`。三者缺一返回 `None`，让装配根
继续用模板/规则驱动。
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from .contracts import digest_of
from .ports import VALID_THINKING_MODES, ModelReply, ThinkingMode, ToolCall

#: 一次 HTTP 调用的默认超时。planner 的提示词带着全部工具描述，长请求在慢模型上
#: 60s 会直接 ReadTimeout；默认放宽到 120s，并允许用 `LLM_TIMEOUT_S` 覆盖。
DEFAULT_TIMEOUT_S = 120.0
#: 单次生成的最大 token 数。不设上限时模型可能长篇输出，把一次调用拖到超时。
DEFAULT_MAX_TOKENS = 4096
THINKING_MIN_MAX_TOKENS = 8192
#: 异常/日志里回显响应体的上限。
MAX_BODY_CHARS = 500

#: 配置来源，按优先级排列。`LLM_*` 是仓库 `.env` 的命名。
BASE_URL_ENVS: tuple[str, ...] = ("JAGENT_LLM_BASE_URL", "LLM_BASE_URL")
API_KEY_ENVS: tuple[str, ...] = ("JAGENT_LLM_API_KEY", "LLM_API_KEY")
MODEL_ENVS: tuple[str, ...] = ("JAGENT_LLM_MODEL", "LLM_MODEL_NAME")
TIMEOUT_ENVS: tuple[str, ...] = ("JAGENT_LLM_TIMEOUT_S", "LLM_TIMEOUT_S")
MAX_TOKENS_ENVS: tuple[str, ...] = ("JAGENT_LLM_MAX_TOKENS", "LLM_MAX_TOKENS")
#: 关掉推理型模型的「思考过程」（DashScope 的 enable_thinking）。推理 token 会
#: 吃掉 max_tokens 并把单次调用拖到分钟级；planner 只需要结构化输出，不需要思考。
DISABLE_THINKING_ENVS: tuple[str, ...] = (
    "JAGENT_LLM_DISABLE_THINKING",
    "LLM_DISABLE_THINKING",
)
REASONING_EFFORT_ENVS: tuple[str, ...] = (
    "JAGENT_LLM_REASONING_EFFORT",
    "LLM_REASONING_EFFORT",
)
TIERED_THINKING_ENVS: tuple[str, ...] = (
    "JAGENT_LLM_TIERED_THINKING",
    "LLM_TIERED_THINKING",
)
_THINKING_KEYS: tuple[str, ...] = ("enable_thinking", "thinking", "reasoning_effort")


def _is_deepseek_url(base_url: str) -> bool:
    return "api.deepseek.com" in base_url.lower()


def _is_thinking_globally_disabled(extra: Mapping[str, Any]) -> bool:
    if extra.get("enable_thinking") is False:
        return True
    thinking = extra.get("thinking")
    return isinstance(thinking, Mapping) and thinking.get("type") == "disabled"


def resolve_thinking_payload(
    base_url: str,
    global_extra: Mapping[str, Any],
    *,
    thinking: ThinkingMode,
    tiered_thinking: bool,
    rejected_keys: set[str],
) -> dict[str, Any]:
    """根据全局配置与按次思考档位，确定性地解析出传给模型的参数。"""
    if thinking not in VALID_THINKING_MODES:
        raise ValueError(f"invalid thinking mode: {thinking!r}")
    resolved = {k: v for k, v in global_extra.items() if k not in rejected_keys}
    if _is_thinking_globally_disabled(global_extra):
        resolved.pop("reasoning_effort", None)
        return resolved
    if not tiered_thinking or thinking == "inherit":
        return resolved
    if thinking == "disabled":
        for key in _THINKING_KEYS:
            resolved.pop(key, None)
        if _is_deepseek_url(base_url):
            if "thinking" not in rejected_keys:
                resolved["thinking"] = {"type": "disabled"}
        elif "enable_thinking" not in rejected_keys:
            resolved["enable_thinking"] = False
        return resolved
    # thinking == "enabled"
    if _is_deepseek_url(base_url):
        if "thinking" not in rejected_keys:
            resolved["thinking"] = {"type": "enabled"}
    elif "enable_thinking" not in rejected_keys:
        resolved["enable_thinking"] = True
    return resolved


class ModelCallFailed(RuntimeError):  # noqa: N818
    """这次模型调用失败了：网络 / HTTP 非 2xx / 响应结构不对。

    名字带 `Failed` 而不是 `Error` 是 v8 契约的一部分（调用方按它分类），
    因此这里显式豁免 N818。

    `status_code` 为 `None` 表示没拿到 HTTP 响应（连接失败、超时等）；
    `body` 是截断后的响应体，供失败分类与审计读取。
    """

    def __init__(self, message: str, *, status_code: int | None = None, body: str = "") -> None:
        self.status_code = status_code
        self.body = body[:MAX_BODY_CHARS]
        detail = message
        if status_code is not None:
            detail = f"{detail} (HTTP {status_code})"
        if self.body:
            detail = f"{detail}: {self.body}"
        super().__init__(detail)


def call_digest(system: str, prompt: str) -> str:
    """一次调用的稳定指纹（重放对账 / 去重用）。"""
    return digest_of({"system": system, "prompt": prompt})


# --------------------------------------------------------------------------- #
# 真实适配器：OpenAI 兼容接口
# --------------------------------------------------------------------------- #


def _normalize_base_url(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def _as_count(value: Any) -> int:
    """把 usage 里的 token 数整理成非负 int；缺失/奇怪的值一律 0。"""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, float):
        return max(int(value), 0)
    try:
        return max(int(str(value).strip()), 0)
    except (TypeError, ValueError):
        return 0


def _cached_tokens_of(usage: Mapping[str, Any]) -> int:
    """提取 DeepSeek (`prompt_cache_hit_tokens`) 或 OpenAI (`prompt_tokens_details.cached_tokens`) 缓存命中数。"""
    if usage.get("prompt_cache_hit_tokens") is not None:
        return _as_count(usage.get("prompt_cache_hit_tokens"))
    details = usage.get("prompt_tokens_details")
    if isinstance(details, Mapping) and details.get("cached_tokens") is not None:
        return _as_count(details.get("cached_tokens"))
    return 0


def _extract_message(body: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """`choices[0].message`；结构不对返回 None。"""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, Mapping):
        return None
    message = first.get("message")
    return message if isinstance(message, Mapping) else None


def _extract_tool_calls(message: Mapping[str, Any]) -> tuple[ToolCall, ...]:
    raw_calls = message.get("tool_calls")
    if not isinstance(raw_calls, list):
        return ()
    parsed: list[ToolCall] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, Mapping):
            continue
        fn = item.get("function")
        if not isinstance(fn, Mapping):
            continue
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        call_id = str(item.get("id") or f"call_{idx + 1}")
        raw_args = fn.get("arguments")
        args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {}, ensure_ascii=False)
        parsed.append(ToolCall(id=call_id, name=name, arguments=args_str))
    return tuple(parsed)


def _content_of(body: Mapping[str, Any]) -> str | None:
    """`choices[0].message.content`；结构不对返回 None。"""
    message = _extract_message(body)
    if message is None:
        return None
    content = message.get("content")
    return content if isinstance(content, str) else None


class OpenAICompatibleModel:
    """最小 chat-completions 客户端：`POST {base_url}/chat/completions`。

    `transport` 直接交给 httpx：测试用 `httpx.MockTransport`，生产留 `None`。
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        extra: Mapping[str, Any] | None = None,
        tiered_thinking: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = _normalize_base_url(base_url)
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens
        #: 额外的请求参数（部署配置驱动，例如 {"enable_thinking": False}）。
        self.extra: dict[str, Any] = dict(extra or {})
        self.tiered_thinking = tiered_thinking
        self._rejected_thinking_keys: set[str] = set()
        self._rejected_tool_choice: bool = False
        self._thinking_lock = threading.Lock()
        self.transport = transport

    def _post(self, client: httpx.Client, payload: dict[str, Any]) -> httpx.Response:
        return client.post(
            f"{self.base_url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        return self.complete_messages(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=temperature,
            thinking=thinking,
        )

    def complete_messages(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [dict(msg) for msg in messages],
            "temperature": temperature,
            "stream": False,
        }
        with self._thinking_lock:
            extra_snap = dict(self.extra)
            rejected_snap = set(self._rejected_thinking_keys)
            rejected_tc = self._rejected_tool_choice
        thinking_payload = resolve_thinking_payload(
            self.base_url,
            extra_snap,
            thinking=thinking,
            tiered_thinking=self.tiered_thinking,
            rejected_keys=rejected_snap,
        )
        thinking_enabled = thinking_payload.get("enable_thinking") is True or (
            isinstance(thinking_payload.get("thinking"), Mapping)
            and thinking_payload["thinking"].get("type") == "enabled"
        )
        if self.max_tokens > 0:
            payload["max_tokens"] = (
                max(self.max_tokens, THINKING_MIN_MAX_TOKENS) if thinking_enabled else self.max_tokens
            )
        if tools:
            payload["tools"] = [dict(tool) for tool in tools]
            if tool_choice is not None and not rejected_tc:
                payload["tool_choice"] = tool_choice
        payload.update(thinking_payload)
        try:
            return self._execute_chat(payload)
        except ModelCallFailed as exc:
            if "max_tokens exhausted by reasoning" not in str(exc) or thinking == "disabled":
                raise
            fallback_payload = dict(payload)
            for key in _THINKING_KEYS:
                fallback_payload.pop(key, None)
            with self._thinking_lock:
                extra_snap = dict(self.extra)
                rejected_snap = set(self._rejected_thinking_keys)
            fallback_payload.update(
                resolve_thinking_payload(
                    self.base_url,
                    extra_snap,
                    thinking="disabled",
                    tiered_thinking=self.tiered_thinking,
                    rejected_keys=rejected_snap,
                )
            )
            return self._execute_chat(fallback_payload)

    def _execute_chat(self, payload: dict[str, Any]) -> ModelReply:
        try:
            with httpx.Client(timeout=self.timeout_s, transport=self.transport) as client:
                response = self._post(client, payload)
                # 有些模型不支持关闭思考或不支持某种思考字段：
                # 400 且点名相关参数时，去掉它重试一次，并记住不再带。
                if response.status_code == 400:
                    stripped = False
                    rejected = [k for k in _THINKING_KEYS if k in payload and k in response.text]
                    if rejected:
                        with self._thinking_lock:
                            for key in rejected:
                                self._rejected_thinking_keys.add(key)
                                self.extra.pop(key, None)
                        for key in rejected:
                            payload.pop(key, None)
                        stripped = True
                    if "tool_choice" in payload and "tool_choice" in response.text.lower():
                        with self._thinking_lock:
                            self._rejected_tool_choice = True
                        payload.pop("tool_choice", None)
                        stripped = True
                    if stripped:
                        response = self._post(client, payload)
        except httpx.HTTPError as exc:
            raise ModelCallFailed(f"model request failed: {type(exc).__name__}: {exc}") from exc

        if not 200 <= response.status_code < 300:
            raise ModelCallFailed(
                "model endpoint returned an error",
                status_code=response.status_code,
                body=response.text,
            )
        return self._parse_chat_response(response)

    def _parse_chat_response(self, response: httpx.Response) -> ModelReply:
        try:
            body = response.json()
        except ValueError as exc:
            raise ModelCallFailed(
                "model response is not valid JSON",
                status_code=response.status_code,
                body=response.text,
            ) from exc
        if not isinstance(body, dict):
            raise ModelCallFailed(
                "model response is not a JSON object",
                status_code=response.status_code,
                body=response.text,
            )

        message = _extract_message(body)
        raw_content = message.get("content") if message is not None else None
        content = raw_content if isinstance(raw_content, str) else None
        tool_calls = _extract_tool_calls(message) if message is not None else ()
        raw_reasoning = message.get("reasoning_content") if message is not None else None
        reasoning = raw_reasoning if isinstance(raw_reasoning, str) else ""
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        completion = _as_count(usage.get("completion_tokens"))
        # 空正文 + 无 tool_calls + 有 token 消耗 = 预算被推理过程吃光（推理型模型常见）。
        if not tool_calls and (content is None or (not content.strip() and completion > 0)):
            raise ModelCallFailed(
                "model returned empty content" + (" (max_tokens exhausted by reasoning)" if completion > 0 else ""),
                status_code=response.status_code,
                body=response.text,
            )

        return ModelReply(
            text=content or "",
            tokens_in=_as_count(usage.get("prompt_tokens")),
            tokens_out=completion,
            tokens_cached=_cached_tokens_of(usage),
            tool_calls=tool_calls,
            reasoning_content=reasoning,
            raw=body,
        )


def _first_present(values: Mapping[str, str], names: Sequence[str]) -> str:
    for name in names:
        raw = values.get(name)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def from_env(env: dict[str, str] | None = None) -> OpenAICompatibleModel | None:
    """从环境构造适配器；缺任何一项都返回 `None`（不抛）。

    `env` 显式传入时只读这个 dict（测试用）；为 `None` 时读 `os.environ`。
    """
    values: Mapping[str, str] = os.environ if env is None else env
    base_url = _first_present(values, BASE_URL_ENVS)
    api_key = _first_present(values, API_KEY_ENVS)
    model = _first_present(values, MODEL_ENVS)
    if not (base_url and api_key and model):
        return None
    raw_timeout = _first_present(values, TIMEOUT_ENVS)
    try:
        timeout_s = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT_S
    except ValueError:
        timeout_s = DEFAULT_TIMEOUT_S
    raw_max = _first_present(values, MAX_TOKENS_ENVS)
    try:
        max_tokens = int(raw_max) if raw_max else DEFAULT_MAX_TOKENS
    except ValueError:
        max_tokens = DEFAULT_MAX_TOKENS
    extra: dict[str, Any] = {}
    if _first_present(values, DISABLE_THINKING_ENVS).lower() in {"1", "true", "yes", "on"}:
        if _is_deepseek_url(base_url):
            extra["thinking"] = {"type": "disabled"}
        else:
            extra["enable_thinking"] = False
    else:
        effort = _first_present(values, REASONING_EFFORT_ENVS)
        if effort:
            if _is_deepseek_url(base_url):
                extra["thinking"] = {"type": "enabled"}
            extra["reasoning_effort"] = effort
    raw_tiered = _first_present(values, TIERED_THINKING_ENVS).lower()
    tiered_thinking = raw_tiered not in {"0", "false", "no", "off"}
    return OpenAICompatibleModel(
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout_s=timeout_s,
        max_tokens=max_tokens,
        extra=extra,
        tiered_thinking=tiered_thinking,
    )


# --------------------------------------------------------------------------- #
# 测试替身
# --------------------------------------------------------------------------- #


class ScriptedModel:
    """按脚本顺序回复，并记录每次调用收到的 `(system, prompt)`。"""

    def __init__(self, replies: Sequence[str | ModelReply | dict[str, Any]]) -> None:
        self._replies = list(replies)
        #: 每次 complete 收到的 (system, prompt)，按调用顺序。
        self.calls: list[tuple[str, str]] = []
        #: 每次 complete_messages 收到的 (messages, tools)，按调用顺序。
        self.message_calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []
        #: 每次 complete 收到的 thinking 档位，按调用顺序。
        self.thinking_modes: list[ThinkingMode] = []

    @property
    def digests(self) -> list[str]:
        """每次调用的稳定指纹，便于重放对账。"""
        return [call_digest(system, prompt) for system, prompt in self.calls]

    def _next_reply(self, index: int) -> ModelReply:
        if index >= len(self._replies):
            raise ModelCallFailed(
                f"scripted model exhausted: call #{index + 1} has no reply (scripted {len(self._replies)})"
            )
        reply = self._replies[index]
        if isinstance(reply, ModelReply):
            return reply
        if isinstance(reply, str):
            return ModelReply(text=reply)
        if isinstance(reply, dict):
            return ModelReply(text=json.dumps(reply, ensure_ascii=False), raw=reply)
        raise ModelCallFailed(f"scripted reply #{index + 1} has unsupported type {type(reply).__name__}")

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        if thinking not in VALID_THINKING_MODES:
            raise ValueError(f"invalid thinking mode: {thinking!r}")
        index = len(self.calls)
        self.calls.append((system, prompt))
        self.thinking_modes.append(thinking)
        return self._next_reply(index)

    def complete_messages(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        temperature: float = 0.0,
        thinking: ThinkingMode = "inherit",
    ) -> ModelReply:
        _ = tool_choice
        if thinking not in VALID_THINKING_MODES:
            raise ValueError(f"invalid thinking mode: {thinking!r}")
        msg_list = [dict(msg) for msg in messages]
        tool_list = [dict(tool) for tool in tools] if tools is not None else None
        self.message_calls.append((msg_list, tool_list))
        system = "\n".join(str(m.get("content") or "") for m in msg_list if m.get("role") == "system")
        prompt = "\n".join(str(m.get("content") or "") for m in msg_list if m.get("role") != "system")
        index = len(self.calls)
        self.calls.append((system, prompt))
        self.thinking_modes.append(thinking)
        return self._next_reply(index)
