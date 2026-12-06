"""按「判定标准文档」判定一次执行（LLM 判定，产品层）。

这是用户要的闭环：有标准 → 判过/不过/判不了；没有标准 → 明说无法判定。

边界（不碰 kernel）：
* 模型只读「标准文档 + 执行证据」，输出结构化判定；不执行、不改证据；
* 判定是**评估**，不是 `step.verified` 的验证事实；`run.completed` 语义不变；
* 没有标准文档时不调模型（无标准 = 无法验证），直接返回 found_docs=False；
* 额度耗尽沿用 llm_common 的停止语义（503 model_quota_exhausted）。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .contracts import event_parts
from .standards_doc import documents_text, list_docs
from .testplatform.llm_common import complete_json

MAX_EVIDENCE_CHARS = 12_000
MAX_DOC_CHARS = 40_000

_OUTCOMES = ("pass", "fail", "undecidable")

_SYSTEM = """你是接口验收判定员。只依据「判定标准文档」和「执行证据」判断，不要使用外部知识，不要猜。
对文档里每一条可核对的期望，输出一条判定：
- pass：证据足以说明符合；
- fail：证据足以说明不符合；
- undecidable：证据不足，或文档没有覆盖。
文档没有覆盖的行为，不要编造期望，也不要判 pass。
每条判定必须引用 document（文档名）与 expectation（文档里的一句话），并给出 reason、evidence。
只输出 JSON：
{"summary":"一句话总体结论","verdicts":[
{"document":"...","expectation":"...","outcome":"pass|fail|undecidable","reason":"...","evidence":"..."}]}
"""


def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def evidence_text(events: Iterable[Any], read_artifact: Callable[[str], str] | None = None) -> str:
    """把一次 run 的执行证据压成模型可读的文本（有界）。"""
    lines: list[str] = []
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished":
            continue
        observations = payload.get("observations")
        observations = observations if isinstance(observations, dict) else {}
        parts: list[str] = []
        for key in ("method", "path", "status", "exit_code", "status_verdict", "summary"):
            value = observations.get(key)
            if value not in (None, ""):
                parts.append(f"{key}={value}")
        for key in ("body", "stdout"):
            value = observations.get(key)
            if isinstance(value, str) and value:
                parts.append(f"{key}={value[:400]}")
        line = f"- 步骤 {payload.get('step_id')} [{payload.get('status')}]: " + "; ".join(parts)
        error_code = payload.get("error_code")
        if error_code:
            line += f" | 错误 {error_code}: {str(payload.get('error_message') or '')[:200]}"
        lines.append(line)
    text = "\n".join(lines) or "（没有步骤证据）"
    return text[:MAX_EVIDENCE_CHARS]


def _normalize(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    outcome = str(raw.get("outcome") or "undecidable")
    if outcome not in _OUTCOMES:
        outcome = "undecidable"
    return {
        "document": str(raw.get("document") or ""),
        "expectation": str(raw.get("expectation") or ""),
        "outcome": outcome,
        "reason": str(raw.get("reason") or ""),
        "evidence": str(raw.get("evidence") or ""),
    }


def _overall(verdicts: list[dict[str, Any]]) -> str:
    outcomes = {item["outcome"] for item in verdicts}
    if "fail" in outcomes:
        return "fail"
    if "undecidable" in outcomes or not verdicts:
        return "undecidable"
    return "pass"


def assess(
    root: str | Path,
    events: Iterable[Any],
    run_id: str,
    model: Any,
    *,
    read_artifact: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """按标准文档判定一次执行；没有文档时不调模型。"""
    docs = list_docs(root)
    if not docs:
        return {
            "found_docs": False,
            "run_id": run_id,
            "overall": "undecidable",
            "summary": "没有判定标准文档，无法判定；这次只能提供执行证据。",
            "verdicts": [],
            "documents": [],
            "generated_at": _iso(),
        }

    prompt = (
        "【判定标准文档】\n"
        f"{documents_text(root, limit=MAX_DOC_CHARS)}\n\n"
        "【执行证据】\n"
        f"{evidence_text(events, read_artifact)}\n\n"
        "请输出 JSON。"
    )
    raw = complete_json(model, system=_SYSTEM, prompt=prompt)
    verdicts = [item for item in (_normalize(row) for row in raw.get("verdicts") or []) if item is not None]
    result = {
        "found_docs": True,
        "run_id": run_id,
        "overall": _overall(verdicts),
        "summary": str(raw.get("summary") or ""),
        "verdicts": verdicts,
        "documents": [str(row["name"]) for row in docs],
        "generated_at": _iso(),
    }
    _store(root, run_id, result)
    return result


def _assessments_root(root: str | Path) -> Path:
    return Path(root) / "assessments"


def _store(root: str | Path, run_id: str, payload: dict[str, Any]) -> None:
    if not run_id or "/" in run_id or "\\" in run_id:
        return
    directory = _assessments_root(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_assessment(root: str | Path, run_id: str) -> dict[str, Any] | None:
    if not run_id or "/" in run_id or "\\" in run_id:
        return None
    path = _assessments_root(root) / f"{run_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


__all__ = ["assess", "evidence_text", "load_assessment"]
