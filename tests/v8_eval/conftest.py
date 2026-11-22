"""tests/v8_eval 共享夹具：手工 emit 合法事件流的 rig。

与 tests/v8/conftest 的最小 rig 同构（真 store + 真 fold + 真 Writer），
但不经 Runner 驱动——检查单元测试只需要**可折叠的合法事件流**，用
contracts 的 plan_to_dict 构造真实形状的 payload（不是手拼 dict）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from jagent.contracts import EventType, Plan, Step, plan_to_dict
from jagent.harness.fold import World
from jagent.harness.store import EventStore
from jagent.harness.writer import Writer

SESSION_ID = "s-eval-test"

ENV = {"git_commit": "test", "config_hash": "hash-test"}


@dataclass
class EvalRig:
    root: Path
    store: EventStore
    writer: Writer

    def events(self) -> list:
        return self.store.read()

    # ---------------------------------------------------------------- 事件 --
    def emit(
        self,
        event_type: EventType,
        payload: dict,
        *,
        run_id: str | None = None,
        step_id: str | None = None,
    ) -> None:
        self.writer.emit(event_type, payload, run_id=run_id, step_id=step_id)

    # ---------------------------------------------------------------- 场景 --
    def completed_run(
        self,
        run_id: str = "r1",
        *,
        steps: tuple[str, ...] = ("s1",),
        gated_step: str | None = None,
    ) -> None:
        """一个走到 completed 的 run：started → frozen → 每步 running→passed
        （gated 步额外带审批三件套）→ verified pass → completed。"""
        plan = Plan(steps=tuple(Step(id=sid, tool="fs.read", gated=(sid == gated_step)) for sid in steps))
        self.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": ENV},
            run_id=run_id,
        )
        self.emit(
            EventType.PLAN_FROZEN,
            {"plan": plan_to_dict(plan), "plan_hash": plan.hash(), "version": 1},
            run_id=run_id,
        )
        for sid in steps:
            if sid == gated_step:
                self.emit(
                    EventType.APPROVAL_REQUESTED,
                    {
                        "step_id": sid,
                        "token": f"tok-{run_id}-{sid}",
                        "payload_hash": "p-hash",
                        "expires_at": 0.0,
                    },
                    run_id=run_id,
                    step_id=sid,
                )
                self.emit(
                    EventType.APPROVAL_RECEIVED,
                    {"token": f"tok-{run_id}-{sid}", "decision": "approve"},
                    run_id=run_id,
                    step_id=sid,
                )
                self.emit(
                    EventType.APPROVAL_RESOLVED,
                    {"token": f"tok-{run_id}-{sid}", "applied": True},
                    run_id=run_id,
                    step_id=sid,
                )
            self.emit(
                EventType.STEP_STATE_CHANGED,
                {"step_id": sid, "from": "pending", "to": "running", "reason": "start"},
                run_id=run_id,
                step_id=sid,
            )
            self.emit(
                EventType.STEP_STARTED,
                {"step_id": sid, "attempt": 1, "idempotency_key": f"{run_id}:{sid}"},
                run_id=run_id,
                step_id=sid,
            )
            self.emit(
                EventType.STEP_FINISHED,
                {"step_id": sid, "status": "ok", "artifact_refs": []},
                run_id=run_id,
                step_id=sid,
            )
            self.emit(
                EventType.STEP_VERIFIED,
                {
                    "step_id": sid,
                    "result": "pass",
                    "checks": [],
                    "verification": "contract",
                    "postcondition": "observation_present",
                },
                run_id=run_id,
                step_id=sid,
            )
            self.emit(
                EventType.STEP_STATE_CHANGED,
                {"step_id": sid, "from": "running", "to": "passed", "reason": "verified"},
                run_id=run_id,
                step_id=sid,
            )
        self.emit(EventType.REPORT_RENDERED, {"result": {"summary": "ok"}}, run_id=run_id)
        self.emit(EventType.RUN_COMPLETED, {"result": {"summary": "ok"}}, run_id=run_id)

    def failed_run(self, run_id: str = "r1", *, reason: str = "assert") -> None:
        self.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": ENV},
            run_id=run_id,
        )
        self.emit(EventType.RUN_FAILED, {"reason": reason}, run_id=run_id)

    def cancelled_run(self, run_id: str = "r1", *, reason: str = "user") -> None:
        self.emit(
            EventType.RUN_STARTED,
            {"run_id": run_id, "kind": "execute", "env": ENV},
            run_id=run_id,
        )
        self.emit(EventType.RUN_CANCELLED, {"reason": reason}, run_id=run_id)

    def turn_end(self, outcome: str = "answered") -> None:
        self.emit(EventType.TURN_ENDED, {"outcome": outcome})

    def turn_received(self, text: str = "hi") -> None:
        self.emit(
            EventType.TURN_RECEIVED,
            {"text_hash": f"h-{abs(hash(text))}", "text": text},
        )

    def model_call(
        self,
        *,
        purpose: str = "planner",
        tokens_in: int = 100,
        tokens_out: int = 50,
    ) -> None:
        self.emit(
            EventType.MODEL_CALLED,
            {
                "purpose": purpose,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "duration_ms": 10.0,
            },
        )

    def clarify(self, *, round: int = 1) -> None:
        self.emit(
            EventType.CLARIFY_ASKED,
            {"round": round, "kind": "slot", "questions": []},
        )

    def advice_delivery(
        self,
        *,
        mode: str = "report",
        fallback: bool = False,
        partial: bool = False,
        facts: str = "【事实】\\n- s1 read ok",
        interpretation: str = "总体情况如下。",
    ) -> None:
        """投递路径收尾：advice.delivered（D-060 形状：事实块 + 解读 + fallback）。"""
        delivery = {
            "text": facts + (f"\\n\\n{interpretation}" if interpretation else ""),
            "facts": facts,
            "interpretation": interpretation,
            "fallback": {"bool": fallback, "reason": "x" if fallback else ""},
            "artifact_id": "a1",
        }
        self.emit(
            EventType.ADVICE_DELIVERED,
            {
                "advice": {"body": delivery["text"]},
                "mode": mode,
                "partial": partial,
                "artifact_id": "a1",
                "delivery": delivery,
            },
        )


@pytest.fixture()
def rig(tmp_path: Path):
    store = EventStore(tmp_path / "events.db")
    writer = Writer(store, World(), SESSION_ID)
    item = EvalRig(tmp_path, store, writer)
    yield item
    store.close()
