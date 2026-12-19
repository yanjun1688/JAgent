"""有界动作证据：Executor 与 Checkpoint 共用的唯一摘要/脱敏实现。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .contracts import RedactRules, digest_of
from .llm_text import clip, dump
from .logsupport import redact, redact_personal

#: 单个 passed step 的参数摘要上限；摘要已脱敏，仅用于让累计动作可辨识。
EVIDENCE_ARGS_CHARS = 300


def _bounded_args_excerpt(args: Mapping[str, Any]) -> str:
    """逐值截断并优先展示短标识字段，避免长 content 把 path 等动作身份挤掉。"""

    def shrink(value: Any) -> Any:
        if isinstance(value, str):
            return clip(value, 120)
        if isinstance(value, Mapping):
            return {str(key): shrink(item) for key, item in list(value.items())[:12]}
        if isinstance(value, (list, tuple)):
            return [shrink(item) for item in list(value)[:6]]
        return value

    shrunk = {str(key): shrink(value) for key, value in args.items()}
    ordered = {key: shrunk[key] for key in sorted(shrunk, key=lambda key: (len(dump(shrunk[key])), key))}
    return clip(redact(dump(ordered)), EVIDENCE_ARGS_CHARS)


def evidence_from_args(args: Mapping[str, Any], *, redact_rules: RedactRules | None = None) -> tuple[str, str]:
    """返回 (脱敏限长参数摘要, 脱敏规范参数 digest)。"""
    safe = redact_personal(args, redact_rules) if redact_rules is not None else args
    excerpt = _bounded_args_excerpt(safe)
    digest = digest_of(redact(dump(safe, sort_keys=True)))
    return excerpt, digest


def effect_key(tool: str, args_digest: str, artifact_ids: Sequence[str]) -> str:
    """工具中性的已验证动作 key：只做确定身份/去重，不代表语义名称。"""
    if not args_digest:
        return ""
    return digest_of(
        {
            "tool": str(tool),
            "args_digest": str(args_digest),
            "artifact_ids": sorted({str(item) for item in artifact_ids if str(item)}),
        }
    )
