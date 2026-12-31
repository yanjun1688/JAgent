"""DSH System Prompt 注册表、顺序段排序与严格 {{var}} 插值渲染。"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence

from .models import PromptSection, RenderedPrompt, SectionBreakdown, estimate_tokens

_FORBIDDEN_VARS = frozenset({"__class__", "__dict__", "__globals__", "__proto__", "constructor", "prototype"})
_TAG_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _interpolate_strict(template: str, variables: Mapping[str, str]) -> str:
    """严格替换 {{var}}：未闭合标签、保留名或缺失变量一律 Fail-Closed 抛 ValueError。"""
    stripped = _TAG_RE.sub("", template)
    if "{{" in stripped or "}}" in stripped:
        raise ValueError("模板存在未闭合或非法的 {{...}} 标签")

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in _FORBIDDEN_VARS or key.startswith("__"):
            raise ValueError(f"禁止引用保留名变量: {key}")
        if key not in variables:
            raise ValueError(f"缺少模板变量: {key}")
        return str(variables[key])

    return _TAG_RE.sub(_replace, template)


class PromptRegistry:
    """按 (order, name) 维护系统提示词分段（支持静态前缀与动态后缀分层）。"""

    def __init__(self, initial: Sequence[PromptSection] = ()) -> None:
        self._sections: dict[str, PromptSection] = {s.name: s for s in initial}

    def register(self, section: PromptSection) -> None:
        self._sections[section.name] = section

    def unregister(self, name: str) -> None:
        self._sections.pop(name, None)

    def sections(self) -> list[PromptSection]:
        return list(self._sections.values())


def render_prompt(sections: Sequence[PromptSection], variables: Mapping[str, str] | None = None) -> RenderedPrompt:
    """静态前缀优先、按 (order, name) 排序渲染系统提示词并计算 Prefix Hash。"""
    var_map = dict(variables or {})
    ordered = sorted(sections, key=lambda s: (1 if s.is_dynamic else 0, s.order, s.name))
    static_parts: list[str] = []
    all_parts: list[str] = []
    breakdown: list[SectionBreakdown] = []

    for sec in ordered:
        rendered = (_interpolate_strict(sec.template, var_map) if sec.interpolate else sec.template).strip()
        if not rendered:
            continue
        all_parts.append(rendered)
        if not sec.is_dynamic:
            static_parts.append(rendered)
        breakdown.append(
            SectionBreakdown(
                name=sec.name,
                order=sec.order,
                is_dynamic=sec.is_dynamic,
                chars=len(rendered),
                tokens_est=estimate_tokens(rendered),
            )
        )

    full_text = "\n\n".join(all_parts)
    prefix_text = "\n\n".join(static_parts)
    prefix_hash = hashlib.sha256(prefix_text.encode("utf-8")).hexdigest()[:16]
    return RenderedPrompt(
        system_prompt=full_text,
        prefix_hash=prefix_hash,
        breakdown=tuple(breakdown),
        total_tokens_est=estimate_tokens(full_text),
    )
