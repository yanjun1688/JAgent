"""Planner 的 steps 草稿校验与组装（内部模块）。

只做形状/依赖/工具声明层面的校验；合同语义仍由 ``harness.plancheck`` 裁决。
"""

from __future__ import annotations

from typing import Any

from ...contracts import (
    IntentDecision,
    OnFail,
    Plan,
    SideEffect,
    Step,
    Verify,
    canonical_json,
)
from .util import _evidence_requirements, _names

#: 合法的 on_fail 取值。
_ON_FAIL = frozenset(item.value for item in OnFail)


class PlanBuilder:
    """把 steps payload 校验成 records，再组装成 ``Plan``。"""

    def __init__(self, registry: Any, *, max_steps: int = 8) -> None:
        self._registry = registry
        self._max_steps = max(1, int(max_steps))

    def inspect_steps(
        self,
        steps: list[Any],
        descriptors: dict[str, dict[str, Any]],
        decision: IntentDecision,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        problems: list[str] = []
        if len(steps) > self._max_steps:
            problems.append(f"步数 {len(steps)} 超过上限 {self._max_steps}")
        single = decision.single_step
        if single and len(steps) != 1:
            problems.append(f"这是单步意图，只能输出 1 步，实际 {len(steps)} 步")

        records: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, item in enumerate(steps):
            record, step_problems = self._step(index, item, descriptors, seen)
            problems.extend(step_problems)
            if record is not None:
                if record["id"]:
                    seen.add(record["id"])
                records.append(record)

        named = [record for record in records if record["id"]]
        problems.extend(self._dependencies(named))
        return records, problems

    def _step(  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
        self,
        index: int,
        item: Any,
        descriptors: dict[str, dict[str, Any]],
        seen: set[str],
    ) -> tuple[dict[str, Any] | None, list[str]]:
        where = f"steps[{index}]"
        if not isinstance(item, dict):
            return None, [f"{where} 必须是 JSON 对象，实际是 {type(item).__name__}"]

        problems: list[str] = []
        raw_id = item.get("id")
        step_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not step_id:
            problems.append(f"{where}.id 必须是非空字符串，实际 {raw_id!r}")
        elif step_id in seen:
            problems.append(f"{where}.id 重复：{step_id!r}（id 必须唯一）")
        name = f"step {step_id!r}" if step_id else where

        tool = item.get("tool")
        tool_name = tool if isinstance(tool, str) else ""
        descriptor: dict[str, Any] | None = None
        if not tool_name:
            problems.append(f"{name}.tool 必须是非空字符串，实际 {tool!r}")
        elif tool_name not in descriptors:
            known = ", ".join(sorted(descriptors)) or "（无）"
            problems.append(f"{name}.tool={tool_name!r} 不在可用工具里（可用：{known}）")
        else:
            descriptor = descriptors[tool_name]

        args = item.get("args", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            problems.append(f"{name}.args 必须是 JSON 对象（dict），实际是 {type(args).__name__}")
            args = {}
        else:
            try:
                canonical_json(args)
            except (TypeError, ValueError) as exc:
                problems.append(f"{name}.args 不是 JSON 可编码的 dict：{exc}")

        raw_deps = item.get("depends_on", [])
        if raw_deps is None:
            raw_deps = []
        if not isinstance(raw_deps, list) or any(not isinstance(dep, str) for dep in raw_deps):
            problems.append(f"{name}.depends_on 必须是字符串数组，实际 {raw_deps!r}")
            deps: list[str] = []
        else:
            deps = list(raw_deps)

        on_fail = item.get("on_fail", OnFail.REPAIR.value)
        if not isinstance(on_fail, str) or on_fail not in _ON_FAIL:
            problems.append(f"{name}.on_fail 必须是 {'/'.join(sorted(_ON_FAIL))} 之一，实际 {on_fail!r}")
            on_fail = OnFail.REPAIR.value

        gated = item.get("gated", False)
        if not isinstance(gated, bool):
            problems.append(f"{name}.gated 必须是布尔值，实际 {gated!r}")
            gated = False

        verify, verify_problems = self._verify(name, item.get("verify"), tool_name, descriptor)
        problems.extend(verify_problems)

        record = {
            "id": step_id,
            "tool": tool_name,
            "args": args,
            "depends_on": deps,
            "verify": verify,
            "on_fail": on_fail,
            "gated": gated,
        }
        return record, problems

    def _verify(
        self,
        name: str,
        raw: Any,
        tool_name: str,
        descriptor: dict[str, Any] | None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """解析一步的验证声明；"合同里有没有这个后置条件"由 plancheck 统一裁决。"""
        if raw is None:
            return None, []

        if not isinstance(raw, dict):
            return None, [f'{name}.verify 必须是对象 {{"postcondition": "...", "params": {{}}, "needs": [...]}}']

        postcondition, problems = self._verify_postcondition(name, raw)
        params, param_problems = self._verify_params(name, raw.get("params", {}))
        needs, need_problems = self._verify_needs(name, raw.get("needs", []), tool_name, descriptor)
        problems.extend(param_problems)
        problems.extend(need_problems)
        record = {"postcondition": postcondition, "params": params, "needs": needs}
        return record, problems

    @staticmethod
    def _verify_postcondition(name: str, raw: dict[str, Any]) -> tuple[str, list[str]]:
        postcondition = raw.get("postcondition")
        if not isinstance(postcondition, str) or not postcondition.strip():
            return "", [f"{name}.verify.postcondition 必须是非空字符串，实际 {postcondition!r}"]
        return postcondition, []

    @staticmethod
    def _verify_params(name: str, raw: Any) -> tuple[dict[str, Any], list[str]]:
        params: Any = {} if raw is None else raw
        if not isinstance(params, dict):
            return {}, [f"{name}.verify.params 必须是 JSON 对象（dict），实际 {type(params).__name__}"]
        try:
            canonical_json(params)
        except (TypeError, ValueError) as exc:
            return {}, [f"{name}.verify.params 不是 JSON 可编码的 dict：{exc}"]
        return params, []

    def _verify_needs(
        self,
        name: str,
        raw: Any,
        tool_name: str,
        descriptor: dict[str, Any] | None,
    ) -> tuple[list[str], list[str]]:
        raw_needs: Any = [] if raw is None else raw
        if not isinstance(raw_needs, list) or any(not isinstance(need, str) or not need.strip() for need in raw_needs):
            return [], [f"{name}.verify.needs 必须是字符串数组（可空），实际 {raw_needs!r}"]
        needs = [str(need) for need in raw_needs]
        if not tool_name or descriptor is None:
            return needs, []
        declared = self._observations(tool_name, descriptor)
        undeclared = [need for need in needs if need not in declared]
        if not undeclared:
            return needs, []
        known = ", ".join(sorted(declared)) or "（无）"
        return needs, [
            f"{name}.verify.needs 引用了工具 {tool_name!r} 未声明的观测 "
            f"{', '.join(repr(need) for need in undeclared)}；"
            f"{tool_name!r} 声明的观测只有：{known}"
        ]

    def _dependencies(self, records: list[dict[str, Any]]) -> list[str]:
        """存在性 → 成环 → 声明顺序。三步都过才算合法。"""
        problems: list[str] = []
        ids = [record["id"] for record in records]
        if len(ids) != len(set(ids)):
            return problems  # id 重复已经报过，依赖图不可信，不再二次判定

        by_id = {record["id"]: record for record in records}
        broken = False
        for record in records:
            for dep in record["depends_on"]:
                if dep == record["id"]:
                    problems.append(f"step {record['id']!r}.depends_on 不能依赖自己")
                    broken = True
                elif dep not in by_id:
                    problems.append(f"step {record['id']!r}.depends_on 指向不存在的 step {dep!r}")
                    broken = True
        if broken:
            return problems

        cycle = self._cycle(records)
        if cycle:
            return [*problems, cycle]

        position = {record["id"]: index for index, record in enumerate(records)}
        for record in records:
            for dep in record["depends_on"]:
                if position[dep] >= position[record["id"]]:
                    problems.append(f"step {record['id']!r}.depends_on 引用了 {dep!r}，但依赖只能指向前面已声明的 step")
        return problems

    @staticmethod
    def _cycle(records: list[dict[str, Any]]) -> str:
        probe = Plan(
            steps=tuple(
                Step(
                    id=record["id"],
                    tool=record["tool"] or "?",
                    depends_on=tuple(record["depends_on"]),
                )
                for record in records
            )
        )
        try:
            probe.order()
        except ValueError as exc:
            return f"depends_on 成环：{exc}"
        return ""

    def _spec(self, name: str) -> Any:
        getter = getattr(self._registry, "get", None)
        if getter is None:
            return None
        try:
            return getter(name)
        except Exception:  # pragma: no cover - registry 不认识这个工具
            return None

    def _observations(self, name: str, descriptor: dict[str, Any]) -> set[str]:
        """声明过的观测名：descriptor 与 registry 的并集（registry 是声明正本）。"""
        declared: set[str] = set()
        declared.update(_names(descriptor.get("observations")))
        spec = self._spec(name)
        if spec is not None:
            raw = spec.get("observations") if isinstance(spec, dict) else getattr(spec, "observations", None)
            declared.update(_names(raw))
        return declared

    def _side_effect(self, name: str, descriptor: dict[str, Any]) -> str:
        raw = descriptor.get("side_effect")
        if raw is None:
            spec = self._spec(name)
            raw = spec.get("side_effect") if isinstance(spec, dict) else getattr(spec, "side_effect", None)
        value = raw.value if isinstance(raw, SideEffect) else raw
        return value.strip().lower() if isinstance(value, str) else ""

    def build(
        self,
        records: list[dict[str, Any]],
        descriptors: dict[str, dict[str, Any]],
        *,
        then: str | None = None,
        evidence_requires: Any = None,
    ) -> Plan:
        steps: list[Step] = []
        for record in records:
            side_effect = self._side_effect(record["tool"], descriptors[record["tool"]])
            gated = bool(record["gated"]) or side_effect == "irreversible"
            steps.append(
                Step(
                    id=record["id"],
                    tool=record["tool"],
                    args=record["args"],
                    depends_on=tuple(record["depends_on"]),
                    verify=(
                        None
                        if record["verify"] is None
                        else Verify(
                            postcondition=record["verify"]["postcondition"],
                            params=dict(record["verify"]["params"]),
                            needs=tuple(record["verify"]["needs"]),
                        )
                    ),
                    on_fail=OnFail(record["on_fail"]),
                    gated=gated,
                )
            )
        return Plan(
            steps=tuple(steps),
            then=then,
            evidence_requires=_evidence_requirements(evidence_requires),
        )
