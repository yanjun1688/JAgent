"""Deterministic document delivery: successful fs.read results → reply attachments."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Any

from .contracts import Event, EventType, Step
from .harness.artifacts import ArtifactStore
from .types import DeliveryDocument, FrozenPlan

MAX_DOCUMENTS = 8
MAX_DOCUMENT_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 1024 * 1024

_FORMATS: dict[str, tuple[str, str]] = {
    ".md": ("markdown", "text/markdown; charset=utf-8"),
    ".markdown": ("markdown", "text/markdown; charset=utf-8"),
    ".json": ("json", "application/json"),
    ".py": ("python", "text/x-python; charset=utf-8"),
    ".ts": ("typescript", "text/plain; charset=utf-8"),
    ".tsx": ("typescript", "text/plain; charset=utf-8"),
    ".js": ("javascript", "text/javascript; charset=utf-8"),
    ".jsx": ("javascript", "text/javascript; charset=utf-8"),
    ".yaml": ("yaml", "application/yaml; charset=utf-8"),
    ".yml": ("yaml", "application/yaml; charset=utf-8"),
    ".toml": ("toml", "application/toml; charset=utf-8"),
    ".sh": ("bash", "text/x-shellscript; charset=utf-8"),
    ".ps1": ("powershell", "text/plain; charset=utf-8"),
    ".html": ("html", "text/html; charset=utf-8"),
    ".css": ("css", "text/css; charset=utf-8"),
    ".sql": ("sql", "text/plain; charset=utf-8"),
    ".xml": ("xml", "application/xml; charset=utf-8"),
    ".csv": ("csv", "text/csv; charset=utf-8"),
}


def collect_delivery_documents(
    plan: FrozenPlan,
    events: Sequence[Event],
    artifacts: ArtifactStore,
    *,
    max_documents: int = MAX_DOCUMENTS,
    max_document_bytes: int = MAX_DOCUMENT_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> tuple[DeliveryDocument, ...]:
    """Return full text of successful ``fs.read`` steps, bounded in number and size."""
    steps = {step.id: step for step in plan.steps}
    documents: list[DeliveryDocument] = []
    seen: set[str] = set()
    total = 0
    for event in events:
        if event.type is not EventType.STEP_FINISHED or event.payload.get("status") != "ok":
            continue
        step = steps.get(str(event.payload.get("step_id") or ""))
        if step is None or step.tool != "fs.read":
            continue
        data = _full_data(event, artifacts)
        content = data.get("content")
        if not isinstance(content, str):
            continue
        path = _document_path(data, step)
        if not path or path in seen:
            continue
        language, mime = _format_for(path)
        raw = content.encode("utf-8")
        remain = max_total_bytes - total
        if len(documents) >= max_documents or remain < 1:
            break
        delivered = content
        truncated = bool(isinstance(step.args, dict) and step.args.get("max_lines") is not None)
        cap = min(max_document_bytes, remain)
        if len(raw) > cap:
            delivered = raw[:cap].decode("utf-8", errors="ignore")
            truncated = True
        documents.append(
            DeliveryDocument(
                path=path,
                content=delivered,
                mime=mime,
                language=language,
                bytes=len(raw),
                truncated=truncated,
            )
        )
        seen.add(path)
        total += len(delivered.encode("utf-8"))
    return tuple(documents)


def _full_data(event: Event, artifacts: ArtifactStore) -> dict[str, Any]:
    """Read the unbounded data artifact; STEP_FINISHED.observations is intentionally clipped."""
    artifact_id = event.payload.get("data_artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id:
        return {}
    try:
        raw = json.loads(artifacts.get_text(artifact_id))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _document_path(data: dict[str, Any], step: Step) -> str:
    path = data.get("path")
    if isinstance(path, str) and path.strip():
        return PurePosixPath(path).as_posix()
    planned = step.args.get("path") if isinstance(step.args, dict) else None
    if isinstance(planned, str) and planned.strip() and "{{" not in planned:
        return PurePosixPath(planned).as_posix()
    return ""


def _format_for(path: str) -> tuple[str, str]:
    suffix = PurePosixPath(path).suffix.lower()
    return _FORMATS.get(suffix, ("text", "text/plain; charset=utf-8"))
