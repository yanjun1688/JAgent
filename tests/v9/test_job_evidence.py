"""P1-B：实际绑定参数与工具中性 effect 证据。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from jagent.pes.config import load_config
from jagent.pes.contracts import EventType
from jagent.pes.evidence import EVIDENCE_ARGS_CHARS, effect_key, evidence_from_args
from jagent.pes.jobs import build_checkpoint
from jagent.pes.model import ScriptedModel
from jagent.pes.pipeline import RequestSpec
from jagent.pes.wiring import build_pes

PLAN_BOUND = {
    "kind": "plan",
    "rationale": "写入种子，读回，再绑定实际值写入目标文件",
    "tasks": [
        {
            "key": "t1",
            "capability": "fs_write",
            "args": {"path": "seed.txt", "content": "hello-bound"},
            "depends_on": [],
        },
        {"key": "t2", "capability": "fs_read", "args": {"path": "seed.txt"}, "depends_on": ["t1"]},
        {
            "key": "t3",
            "capability": "fs_write",
            "args": {"path": "bound.txt", "content": "{{t2.content}}"},
            "depends_on": ["t2"],
        },
    ],
}
SUMMARY_BOUND = {
    "conclusion": "已写入并复制。",
    "reasons": [{"text": "三步骤通过", "kind": "sourced", "ref": "step:t3"}],
}


def test_evidence_from_args_redacts_bounds_and_is_order_independent() -> None:
    secret = "sk-ABCDEF1234567890"
    rules = load_config().redact
    args = {"path": "secret.txt", "content": f"prefix {secret} " + "长" * 500}
    excerpt, digest = evidence_from_args(args, redact_rules=rules)
    assert len(excerpt) <= EVIDENCE_ARGS_CHARS and len(digest) == 64
    assert secret not in excerpt and "<redacted>" in excerpt
    assert '"path":"secret.txt"' in excerpt  # 长 content 不会挤掉短标识 path

    reversed_args = {"content": args["content"], "path": args["path"]}
    assert evidence_from_args(reversed_args, redact_rules=rules) == (excerpt, digest)
    other = evidence_from_args({**args, "path": "other.txt"}, redact_rules=rules)
    assert other[1] != digest

    assert effect_key("fs_write", digest, ["b", "a"]) == effect_key("fs_write", digest, ["a", "b"])
    assert effect_key("fs_read", digest, ["a", "b"]) != effect_key("fs_write", digest, ["a", "b"])
    assert effect_key("fs_write", "", []) == ""


def test_checkpoint_prefers_executor_bound_args_and_marks_legacy_as_declared(tmp_path: Path) -> None:
    model = ScriptedModel([PLAN_BOUND, SUMMARY_BOUND])
    app = build_pes(tmp_path, model=model, with_mcp=False)
    try:
        outcome = app.pipeline.handle(RequestSpec(text="复制文件", session_id="s_bound_args"))
        assert outcome.status == "completed", outcome
        assert (tmp_path / "ws" / outcome.request_id / "bound.txt").read_text(encoding="utf-8") == "hello-bound"
        events = app.store.read(run_id=outcome.request_id)
        rules = load_config().redact
        checkpoint = build_checkpoint(events, epoch=1, run_id=outcome.request_id, redact_rules=rules)
        step_t3 = next(step for step in checkpoint["steps"] if step["id"] == "t3")
        assert step_t3["args_source"] == "bound"
        assert "hello-bound" in step_t3["args_excerpt"]
        assert "{{t2.content}}" not in step_t3["args_excerpt"]
        assert len(step_t3["effect_key"]) == 64

        finished = next(
            event for event in events if event.type is EventType.STEP_FINISHED and event.payload.get("step_id") == "t3"
        )
        assert finished.payload["bound_args_excerpt"] == step_t3["args_excerpt"]
        assert finished.payload["bound_args_digest"] == step_t3["args_digest"]

        # 旧运行事件没有 bound_args_* 字段：仍能生成 Checkpoint，回退到声明参数并明确标注。
        legacy_events = [
            replace(
                event,
                payload={
                    key: value
                    for key, value in event.payload.items()
                    if key not in ("bound_args_excerpt", "bound_args_digest")
                },
            )
            if event.type is EventType.STEP_FINISHED
            else event
            for event in events
        ]
        legacy = build_checkpoint(legacy_events, epoch=1, run_id=outcome.request_id, redact_rules=rules)
        legacy_t3 = next(step for step in legacy["steps"] if step["id"] == "t3")
        assert legacy_t3["args_source"] == "declared"
        assert "{{t2.content}}" in legacy_t3["args_excerpt"]
        assert legacy_t3["args_digest"] != step_t3["args_digest"]
        assert len(legacy_t3["effect_key"]) == 64
    finally:
        app.close()
