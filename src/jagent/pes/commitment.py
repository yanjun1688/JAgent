"""承诺裁决：一次失败之后走哪条路。

第一性原理（为什么是这样，而不是"策略表")：

1. **损伤只算下游。** 失败的这一步反正要重做，把它自己算进损伤，会让任何
   两步以内的计划一失败就接近 1.0，阈值永远触发 replan——REPAIR 变成死代码。
   损伤衡量的是"这次失败会让多少**别的**已完成工作作废"。

2. **阈值随并行度放宽。** 全串行计划里一步失败等于后续全废（容忍度低）；
   w 条并行链时同样的失败只毁 1/w，阈值应随宽度放大（arXiv:2611.19663）。

3. **三类失败语义不同，不能混成一个开关。**
   - `transient`：网络/限流，重试有意义，且重试代价最低；
   - `deterministic`：计划前提不成立（文件不存在、参数非法），重跑必然同样失败，
     只能把失败事实交回 Planning；
   - `assertion`：工具成功但结果不符，浅损伤时本步重跑/换参有意义。

   所以 REPAIR 只属于 `assertion`；REPAIR 次数用尽后退化为 REPLAN，而不是无限重跑。
"""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import FailureClass
from .types import CommitmentPolicy, Decision


@dataclass(frozen=True)
class FailureInfo:
    """一次失败的结构化裁决：给事件流与 pipeline 共用。"""

    step_id: str
    failure_class: str
    error_code: str | None
    damage: float
    threshold: float
    decision: str
    error_message: str = ""


def downstream_steps(graph: dict[str, set[str]], step_id: str) -> set[str]:
    """包含自身及所有受影响的下游步骤 id。"""
    affected = {step_id}
    changed = True
    while changed:
        changed = False
        for key, deps in graph.items():
            if key not in affected and deps & affected:
                affected.add(key)
                changed = True
    return affected


def graph_damage(graph: dict[str, set[str]], step_id: str) -> float:
    """损伤深度 = 受影响的**下游**步数 / 总步数（不含自身）。"""
    total = max(1, len(graph))
    downstream = downstream_steps(graph, step_id)
    return min(1.0, len(downstream - {step_id}) / total)


def plan_parallelism(graph: dict[str, set[str]]) -> int:
    """计划并行宽度：同一层可并行的最大任务数（全串行 = 1）。"""
    if not graph:
        return 1
    depth: dict[str, int] = {}

    def level(key: str, trail: frozenset[str] = frozenset()) -> int:
        if key in depth:
            return depth[key]
        if key in trail:
            return 1
        deps = graph.get(key) or set()
        value = 1 + max((level(dep, trail | {key}) for dep in deps), default=0)
        depth[key] = value
        return value

    widths: dict[int, int] = {}
    for key in graph:
        widths[level(key)] = widths.get(level(key), 0) + 1
    return max(widths.values()) if widths else 1


def decide(
    *,
    policy: CommitmentPolicy,
    graph: dict[str, set[str]],
    step_id: str,
    failure: FailureClass,
    attempt: int = 1,
    repairs: int = 0,
    error_code: str | None = None,
    error_message: str = "",
    allow_transient_retry: bool = True,
) -> FailureInfo:
    """按失败类别与损伤深度给出裁决。纯函数，便于单测与回放。"""
    damage = graph_damage(graph, step_id)
    threshold = policy.threshold_for(plan_parallelism(graph))

    if failure is FailureClass.TRANSIENT:
        decision = (
            Decision.RETRY if allow_transient_retry and attempt <= policy.max_retries_transient else Decision.REPLAN
        )
    elif failure is FailureClass.DETERMINISTIC:
        # 前提不成立：同一份参数重跑没有意义。
        decision = Decision.REPLAN
    elif damage >= threshold:
        decision = Decision.REPLAN
    elif repairs < policy.max_repair_attempts:
        decision = Decision.REPAIR
    else:
        # 局部重跑用尽仍然失败 → 交回 Planning（有界修订）。
        decision = Decision.REPLAN

    return FailureInfo(
        step_id=step_id,
        failure_class=failure.value,
        error_code=error_code,
        damage=damage,
        threshold=threshold,
        decision=decision.value,
        error_message=error_message,
    )
