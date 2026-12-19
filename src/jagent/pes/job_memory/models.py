"""Task State 的可序列化派生模型（不是事实源，全部可从 Job 事件重建）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvidenceRecord:
    ref: str
    epoch: int
    step_id: str
    tool: str
    verification: str
    artifact_ids: tuple[str, ...] = ()
    side_effect: str = "unknown"
    args_digest: str = ""
    args_excerpt: str = ""
    args_source: str = ""
    effect_key: str = ""


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    sha256: str
    epoch: int
    mime: str = ""
    bytes: int = 0


@dataclass(frozen=True)
class AttemptRecord:
    epoch: int
    step_id: str
    tool: str
    status: str
    error_code: str = ""


@dataclass(frozen=True)
class SideEffectRecord:
    ref: str
    epoch: int
    tool: str
    side_effect: str
    artifact_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class DecisionRecord:
    epoch: int
    decision: str
    reason: str
    evidence_refs: tuple[str, ...] = ()
    next_focus: str = ""


@dataclass
class TaskState:
    job_id: str = ""
    epoch_cursor: int = 0
    last_checkpoint_digest: str = ""
    evidence: list[EvidenceRecord] = field(default_factory=list)
    artifacts: list[ArtifactRecord] = field(default_factory=list)
    attempts: list[AttemptRecord] = field(default_factory=list)
    side_effects: list[SideEffectRecord] = field(default_factory=list)
    decisions: list[DecisionRecord] = field(default_factory=list)
    rollup_digests: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
