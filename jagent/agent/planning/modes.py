"""Planner 的 mode 解析与草稿校验（内部模块）。

只做形状校验：JSON/mode/payload 的类型与长度。合同语义仍由 plancheck 裁决。
"""

from __future__ import annotations

import json
import re
from typing import Any

from ...contracts import Advice, AdviceDraft, ClarifyDraft, MemoryDraft, MemoryEntry, Question, ReplyDraft
from .util import _strip_fence

#: 输出模式 → 各自的 payload 字段名（memory 为 D-030 L2 的长期记忆起草）。
_MODES: dict[str, str] = {
    "steps": "steps",
    "clarify": "questions",
    "reply": "text",
    "advice": "advice",
    "memory": "entries",
}

#: 长期记忆的合法类别（D-030：M5 四类全做）。
_MEMORY_CATEGORIES = frozenset({"user", "feedback", "project", "reference"})

#: clarify 模式的本地校验参数。
_SLOT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MAX_QUESTIONS = 3
_QUESTION_CLIP = 300
_OPTION_CLIP = 60
_MAX_OPTIONS = 6

#: reply / advice 的长度上限（与 turn 输入上限 2000 对称；长产出应走工具+产物）。
_REPLY_CLIP = 2000
_ADVICE_CLIP = 4000


class ModeParser:
    """把模型原文解析成 ``(mode, payload)`` 或对应的草稿对象。"""

    @staticmethod
    def parse_mode(raw: str) -> tuple[tuple[str, Any] | None, list[str]]:
        """取 mode 与 payload；形状不对返回 (None, problems)。"""
        body = _strip_fence(raw)
        if not body:
            return None, ["输出为空：需要一个 JSON 对象，mode 取 steps/clarify/reply/advice 之一"]
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            return None, [f"输出不是合法 JSON：{exc}"]
        if not isinstance(data, dict):
            return None, [f"输出必须是 JSON 对象，实际是 {type(data).__name__}"]

        mode = data.get("mode")
        if mode is None and isinstance(data.get("steps"), list):
            mode = "steps"  # 兼容旧格式：只有 steps 数组也认
        if not isinstance(mode, str) or mode not in _MODES:
            return None, [f"mode 必须是 {'/'.join(sorted(_MODES))} 之一，实际 {mode!r}"]

        payload = data.get(_MODES[mode])
        if mode == "steps":
            steps = data.get("steps")
            if not isinstance(steps, list):
                return None, ['steps 模式缺少 steps 数组：顶层必须是 {"mode":"steps","steps":[...]}']
            if not steps:
                return None, ["steps 不能为空：至少要有 1 步"]
            then = data.get("then")
            if then is not None and then != "advice":
                return None, [f'then 只能是 "advice" 或不写，实际 {then!r}']
            return (
                "steps",
                {
                    "steps": steps,
                    "then": then,
                    # 形状不在这里校验：缺失/空值/未知 step 都由 plancheck 报 PlanIssue。
                    "evidence_requires": data.get("evidence_requires"),
                },
            ), []
        return (mode, payload), []

    @staticmethod
    def clarify_draft(payload: Any) -> tuple[ClarifyDraft | None, list[str]]:
        problems: list[str] = []
        if not isinstance(payload, list) or not payload:
            return None, ["clarify.questions 必须是非空数组"]
        if len(payload) > _MAX_QUESTIONS:
            problems.append(f"questions 最多 {_MAX_QUESTIONS} 个，实际 {len(payload)}")

        questions: list[Question] = []
        seen: set[str] = set()
        for index, item in enumerate(payload):
            if not isinstance(item, dict):
                problems.append(f"questions[{index}] 必须是 JSON 对象，实际 {type(item).__name__}")
                continue
            raw_slot = item.get("slot")
            slot = raw_slot.strip() if isinstance(raw_slot, str) else ""
            if not slot or not _SLOT_NAME.match(slot):
                problems.append(f"questions[{index}].slot 必须匹配 [A-Za-z_][A-Za-z0-9_]{{0,63}}，实际 {raw_slot!r}")
                continue
            if slot in seen:
                problems.append(f"questions[{index}].slot 重复：{slot!r}")
                continue
            seen.add(slot)

            raw_text = item.get("text")
            text = raw_text.strip() if isinstance(raw_text, str) else ""
            if not text:
                problems.append(f"questions[{index}].text 必须是非空字符串")
                continue
            text = text[:_QUESTION_CLIP]

            raw_options = item.get("options", [])
            options: tuple[str, ...] = ()
            if isinstance(raw_options, list):
                options = tuple(
                    str(option).strip()[:_OPTION_CLIP]
                    for option in raw_options
                    if isinstance(option, str) and option.strip()
                )[:_MAX_OPTIONS]

            questions.append(Question(slot=slot, text=text, options=options))

        if problems:
            return None, problems
        return ClarifyDraft(questions=tuple(questions)), []

    @staticmethod
    def reply_draft(payload: Any) -> tuple[ReplyDraft | None, list[str]]:
        if not isinstance(payload, str) or not payload.strip():
            return None, ["reply.text 必须是非空字符串"]
        text = payload.strip()
        if len(text) > _REPLY_CLIP:
            return None, [
                f"reply.text 超长（{len(text)} > {_REPLY_CLIP}）：直接回答应精炼；"
                "需要长产出请改用 steps 模式让工具生成产物"
            ]
        return ReplyDraft(text=text), []

    @staticmethod
    def memory_draft(payload: Any) -> tuple[MemoryDraft | None, list[str]]:
        """D-030 L2：解析 memory 模式的待记条目（起草不等于写入，见 Session）。"""
        if not isinstance(payload, list) or not payload:
            return None, ['memory 模式缺少 entries 数组：{"mode":"memory","entries":[...]}']
        entries: list[MemoryEntry] = []
        problems: list[str] = []
        for item in payload[:10]:
            if not isinstance(item, dict):
                problems.append("entries 的每一项必须是对象 {category, content}")
                continue
            category = str(item.get("category") or "").strip()
            content = str(item.get("content") or "").strip()
            if category not in _MEMORY_CATEGORIES:
                problems.append(f"category 必须是 {'/'.join(sorted(_MEMORY_CATEGORIES))} 之一，实际 {category!r}")
                continue
            if not content:
                problems.append("content 不能为空")
                continue
            if len(content) > 300:
                content = content[:300]
            entries.append(MemoryEntry(category=category, content=content))
        if entries:
            return MemoryDraft(entries=tuple(entries)), []
        return None, problems or ["entries 里没有合法条目"]

    @staticmethod
    def advice_draft(payload: Any) -> tuple[AdviceDraft | None, list[str]]:
        problems: list[str] = []
        if not isinstance(payload, dict):
            return None, [f"advice 必须是 JSON 对象，实际是 {type(payload).__name__}"]

        def _strs(key: str) -> tuple[str, ...] | None:
            raw = payload.get(key, [])
            if not isinstance(raw, list):
                return None
            return tuple(str(item).strip() for item in raw if isinstance(item, str) and item.strip())

        raw_body = payload.get("body")
        body = raw_body.strip() if isinstance(raw_body, str) else ""
        if not body:
            problems.append("advice.body 必须是非空字符串")
        elif len(body) > _ADVICE_CLIP:
            problems.append(f"advice.body 超长（{len(body)} > {_ADVICE_CLIP}）")

        info = _strs("info")
        risks = _strs("risks")
        framework = _strs("framework")
        sources = _strs("sources")
        for name, value in (("info", info), ("risks", risks), ("framework", framework), ("sources", sources)):
            if value is None:
                problems.append(f"advice.{name} 必须是字符串数组")

        # 系统声明由系统注入，不采信模型在 JSON 里写的 disclaimer（grounding §2.2）。

        if problems:
            return None, problems
        return (
            AdviceDraft(
                advice=Advice(
                    info=info or (),
                    risks=risks or (),
                    framework=framework or (),
                    sources=sources or (),
                    disclaimer="",
                    body=body,
                )
            ),
            [],
        )
