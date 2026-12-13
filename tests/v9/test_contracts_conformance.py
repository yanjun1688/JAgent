"""契约一致性守卫（PES 版）。

V8 归档时带走了 `tests/v8_arch` 的两条"钉住"测试（事件枚举 ↔ REQUIRED_FIELDS ↔
架构路由表）。这条测试把其中仍然有意义的一半接回来：

1. 每个 `EventType` 都必须有 `REQUIRED_FIELDS`（否则写入期校验会静默放行）；
2. 每个 `EventType` 要么被 `pes/projection.py` 投影，要么在**已废弃清单**里显式登记。
3. 每个 `EventType` 要么有 fold handler、要么是投影层专用（schema-only）事件；
4. 每个 `EventType` 至少在一个生产文件里有 `EventType.X` 引用（防"零生产者"回归）。

第 2 条的意图是"强迫登记"：新增事件如果既不投影、也不登记，测试就红，
避免出现"事件写了但视图看不见"的静默缺口。
"""

from __future__ import annotations

import ast
from pathlib import Path

from jagent.pes.contracts import REQUIRED_FIELDS, EventType
from jagent.pes.harness.fold import _HANDLERS
import jagent.pes.projection as projection_module

#: 只进投影、没有 fold handler 的事件（PES 阶段事件 / 澄清展示）。
PROJECTION_ONLY_EVENTS: frozenset[EventType] = frozenset(
    {
        EventType.CLARIFY_ASKED,
        EventType.CANCEL_REQUESTED,
        EventType.CONTEXT_CREATED,
        EventType.STAGE_STARTED,
        EventType.STAGE_FINISHED,
        EventType.PLAN_DEGRADED,
        EventType.COMMITMENT_DECIDED,
        EventType.SUMMARY_RENDERED,
        EventType.WRITEBACK_COMMITTED,
    }
)

#: PES 自己新增的事件（用于自检：它们必须都在投影里被处理）。
PES_EVENTS: frozenset[EventType] = frozenset(
    {
        EventType.CONTEXT_CREATED,
        EventType.STAGE_STARTED,
        EventType.STAGE_FINISHED,
        EventType.PLAN_DEGRADED,
        EventType.PLAN_REVISED,
        EventType.COMMITMENT_DECIDED,
        EventType.SUMMARY_RENDERED,
        EventType.WRITEBACK_COMMITTED,
    }
)


def _projected_event_names() -> set[str]:
    """静态扫 `pes/projection.py` 里出现的 `EventType.X`。"""
    path = Path(projection_module.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "EventType":
            names.add(node.attr)
    return names


def test_every_event_type_declares_required_fields() -> None:
    assert set(REQUIRED_FIELDS) == set(EventType), (
        set(EventType) - set(REQUIRED_FIELDS),
        set(REQUIRED_FIELDS) - set(EventType),
    )


def test_every_event_is_projected() -> None:
    projected = _projected_event_names()
    unhandled = [event.name for event in EventType if event.name not in projected]
    assert not unhandled, f"事件未投影：{sorted(unhandled)}"


def test_every_event_has_fold_handler_or_is_projection_only() -> None:
    missing = [
        event.name for event in EventType if event not in _HANDLERS and event not in PROJECTION_ONLY_EVENTS
    ]
    assert not missing, f"事件既无 fold handler、也未登记为投影专用：{sorted(missing)}"


def test_every_event_has_a_producer_reference() -> None:
    """AST 扫生产文件：每个事件至少在一个 emit 侧文件里出现。"""
    pes_dir = Path(projection_module.__file__).parent
    producers = [pes_dir / "pipeline.py", pes_dir / "execute.py", pes_dir / "harness" / "executor.py", pes_dir / "harness" / "writer.py"]
    names: set[str] = set()
    for path in producers:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "EventType":
                names.add(node.attr)
    missing = [event.name for event in EventType if event.name not in names]
    assert not missing, f"事件没有任何生产引用：{sorted(missing)}"


def test_pes_events_are_all_projected() -> None:
    projected = _projected_event_names()
    missing = sorted(event.name for event in PES_EVENTS if event.name not in projected)
    assert not missing, f"PES 事件未进投影：{missing}"


#: 编排模块名：执行面（harness/adapters）不得依赖它们，否则层次会倒过来。
ORCHESTRATION_MODULES: frozenset[str] = frozenset(
    {
        "pipeline",
        "planning",
        "execute",
        "summarize",
        "capability",
        "providers",
        "state",
        "projection",
        "wiring",
    }
)


def _relative_import_targets(path: Path, module_parts: list[str]) -> list[str]:
    """模块内所有相对 import 的绝对目标（只取模块路径，不含被 import 的名字）。"""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    targets: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        prefix = module_parts[: len(module_parts) - node.level]
        if node.module:
            targets.append(".".join([*prefix, node.module]))
        for alias in node.names:
            targets.append(".".join([*prefix, *(node.module.split(".") if node.module else []), alias.name]))
    return targets


def test_execution_layer_does_not_import_orchestration() -> None:
    """`pes/harness/` 与 `pes/adapters/` 不得 import 编排模块（依赖方向单向）。"""
    pes_dir = Path(projection_module.__file__).parent
    offenders: list[str] = []
    for sub in ("harness", "adapters"):
        for path in sorted((pes_dir / sub).rglob("*.py")):
            rel_parts = ["jagent", "pes", sub, *path.relative_to(pes_dir / sub).with_suffix("").parts]
            if rel_parts[-1] == "__init__":
                rel_parts = rel_parts[:-1]
            for target in _relative_import_targets(path, rel_parts):
                tail = target.split(".")[3:]  # 去掉 jagent.pes.
                if tail and tail[0] in ORCHESTRATION_MODULES:
                    offenders.append(f"{path.relative_to(pes_dir.parent.parent)}: {target}")
    assert not offenders, "执行面 import 了编排模块：\n" + "\n".join(offenders)
