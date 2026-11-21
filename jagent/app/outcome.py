"""JAgent v8 · turn 出口数据类型。

从 session.py 下沉出来，供 session 与其职责簇协作者（MemoryManager 等）共享，
避免协作者为了构造返回值而反向 import session 造成循环依赖。

session.py 仍 re-export 本类型，外部 `from jagent.app.session import TurnOutcome` 不变。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..contracts import Delivery, IntentDecision, Question, Result


@dataclass
class TurnOutcome:
    status: str  # answered | needs_input | waiting_human
    text: str = ""
    question: Question | None = None
    run_id: str | None = None
    result: Result | None = None
    decision: IntentDecision | None = None
    error_code: str = ""
    #: 对外文本的分级与来源（宪法 v2 I3/I8）：API/UI 的气泡与徽标都读它。
    delivery: Delivery | None = None
