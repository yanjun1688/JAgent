"""系统默认提示词配置加载（单点维护、Fail-Closed 校验）。"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_PROMPTS_PATH = Path(__file__).resolve().parent / "config" / "prompts.toml"


def _require_prompt(section: Mapping[str, Any], key: str, *, section_name: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"prompts.toml 缺少非空提示词 [{section_name}].{key}")
    return value


def _require_section(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    raw = data.get(name)
    if not isinstance(raw, Mapping):
        raise ValueError(f"prompts.toml 缺少配置段 [{name}]")
    return raw


@dataclass(frozen=True)
class PromptBundle:
    """PES 各阶段默认系统提示词集合。"""

    planning_system: str
    planning_multi_epoch_suffix: str
    selector_system: str
    decider_system: str
    summarize_system: str
    summarize_epoch_delta_system: str
    rollup_system: str

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PromptBundle:
        planning = _require_section(data, "planning")
        decider = _require_section(data, "decider")
        summarize = _require_section(data, "summarize")
        rollup = _require_section(data, "rollup")
        return cls(
            planning_system=_require_prompt(planning, "system", section_name="planning"),
            planning_multi_epoch_suffix=_require_prompt(planning, "multi_epoch_suffix", section_name="planning"),
            selector_system=_require_prompt(planning, "selector_system", section_name="planning"),
            decider_system=_require_prompt(decider, "system", section_name="decider"),
            summarize_system=_require_prompt(summarize, "system", section_name="summarize"),
            summarize_epoch_delta_system=_require_prompt(summarize, "epoch_delta_system", section_name="summarize"),
            rollup_system=_require_prompt(rollup, "system", section_name="rollup"),
        )


def load_prompts(path: Path) -> PromptBundle:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return PromptBundle.from_mapping(data)


@lru_cache(maxsize=1)
def default_prompts() -> PromptBundle:
    return load_prompts(DEFAULT_PROMPTS_PATH)
