"""E5 长任务记忆：Job 级 Task State、Rollup Checkpoint 与有界 Context Pack。

与用户对话的 session memory 隔离：本包只读 Job 事件投影，不写 session memory。
"""

from .context import assemble_context_pack, retrieve_evidence
from .models import (
    ArtifactRecord,
    AttemptRecord,
    DecisionRecord,
    EvidenceRecord,
    SideEffectRecord,
    TaskState,
)
from .rollup import (
    build_rollup,
    rollup_candidates,
    unrolled_checkpoints,
    validate_rollup,
)
from .state import build_task_state

__all__ = [
    "ArtifactRecord",
    "AttemptRecord",
    "DecisionRecord",
    "EvidenceRecord",
    "SideEffectRecord",
    "TaskState",
    "assemble_context_pack",
    "build_rollup",
    "build_task_state",
    "retrieve_evidence",
    "rollup_candidates",
    "unrolled_checkpoints",
    "validate_rollup",
]
