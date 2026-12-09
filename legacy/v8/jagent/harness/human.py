"""JAgent v8 · 人工闸口（HumanCenter）。

门（gate）不是阻塞调用，而是三段事件：
`APPROVAL_REQUESTED + RUN_SUSPENDED` → 等外部决策 → `APPROVAL_RECEIVED + APPROVAL_RESOLVED + RUN_RESUMED`。
挂起是事实，恢复也是事实；两次写在同一个数据源里，重启后仍能重建「谁在等谁」。
`amend` 是例外：它不是同意，不推进 run，只写一条
`APPROVAL_RESOLVED{applied:false, reason:"amend"}` 事实并返回 False，token 原样保留。

三条纪律：
- token 一次性：解析成功后 `approval` 即被清空，重复解析走 duplicate 分支（返回 False，但不抛）；
- 过期即拒绝：过期不是异常，是一条带 `reason: "expired"` 的 resolved 事实；
- 决策词表固定：`approve / amend / reject`，别的直接 ValueError（调用方写错了，不该污染事件流）。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from ..contracts import ApprovalResolution, EventType
from .writer import Writer

#: 唯一合法的决策词表。
DECISIONS: frozenset[str] = frozenset({"approve", "amend", "reject"})

#: 缺省有效期（秒）。一小时：够人看到，又不至于让旧 token 永久可用。
DEFAULT_TTL_S = 3600.0


class HumanCenter:
    def __init__(
        self,
        writer: Writer,
        *,
        ttl_s: float = DEFAULT_TTL_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._writer = writer
        self._ttl_s = float(ttl_s)
        self._clock = clock

    # ------------------------------------------------------------------ open --
    def request(
        self,
        run_id: str,
        step_id: str,
        payload_hash: str,
        *,
        context: str = "",
        ttl_s: float | None = None,
    ) -> str:
        """登记一次审批请求并挂起 run，返回一次性 token。"""
        token = uuid.uuid4().hex
        expires_at = self._clock() + (self._ttl_s if ttl_s is None else float(ttl_s))

        self._writer.emit(
            EventType.APPROVAL_REQUESTED,
            {
                "step_id": step_id,
                "token": token,
                "payload_hash": payload_hash,
                "expires_at": expires_at,
                "context": context,
                "kind": "gate",
            },
            run_id=run_id,
            step_id=step_id,
        )
        self._writer.emit(
            EventType.RUN_SUSPENDED,
            {"at_step": step_id},
            run_id=run_id,
            step_id=step_id,
        )
        return token

    # ---------------------------------------------------------------- close --
    def resolve(
        self,
        run_id: str,
        token: str,
        decision: str,
        *,
        comment: str = "",
    ) -> bool:
        """布尔视图：只有真正让 run 前进才算 True。"""
        return self.resolve_detail(run_id, token, decision, comment=comment) is ApprovalResolution.APPLIED

    def resolve_detail(
        self,
        run_id: str,
        token: str,
        decision: str,
        *,
        comment: str = "",
    ) -> ApprovalResolution:
        """一次审批解析的四种结果；调用方按结果决定 409 / 取消 / 继续等待。"""
        if decision not in DECISIONS:
            raise ValueError(f"unknown decision {decision!r}; expected one of {sorted(DECISIONS)}")

        approval = self._approval_of(run_id)
        # token 成功后 approval 会被清空；重复解析仍要能回答“这是哪个 step 的审批”。
        step_id = str((approval or {}).get("step_id") or self._step_for_token(run_id, token))
        if approval is None or approval.get("token") != token:
            # 未知 token / 已经解析过 / 被新的请求覆盖：都是 duplicate，不是错误。
            self._writer.emit(
                EventType.APPROVAL_RESOLVED,
                {
                    "token": token,
                    "step_id": step_id,
                    "applied": False,
                    "duplicate": True,
                    "decision": decision,
                },
                run_id=run_id,
            )
            return ApprovalResolution.DUPLICATE

        with self._writer.commit(), self._writer.world.lock:
            # 原子一次性：上面那次读可能在并发下已过期，这里直接读投影复查
            # （不走 _approval_of——调用方可能 patch 它制造交错）
            approval = self._approval_direct(run_id)
            if approval is None or approval.get("token") != token:
                self._writer.emit(
                    EventType.APPROVAL_RESOLVED,
                    {
                        "token": token,
                        "step_id": step_id,
                        "applied": False,
                        "duplicate": True,
                        "decision": decision,
                    },
                    run_id=run_id,
                )
                return ApprovalResolution.DUPLICATE
            expires_at = approval.get("expires_at")
            now = self._clock()
            if expires_at is not None and now > float(expires_at):
                self._writer.emit(
                    EventType.APPROVAL_RESOLVED,
                    {
                        "token": token,
                        "step_id": step_id,
                        "applied": False,
                        "duplicate": False,
                        "decision": decision,
                        "reason": "expired",
                        "clear_approval": True,
                    },
                    run_id=run_id,
                )
                return ApprovalResolution.EXPIRED

            if decision == "amend":
                self._writer.emit(
                    EventType.APPROVAL_RESOLVED,
                    {
                        "token": token,
                        "step_id": step_id,
                        "applied": False,
                        "duplicate": False,
                        "decision": decision,
                        "reason": "amend",
                    },
                    run_id=run_id,
                )
                return ApprovalResolution.AMEND

            self._writer.emit(
                EventType.APPROVAL_RECEIVED,
                {"token": token, "decision": decision, "comment": comment},
                run_id=run_id,
            )
            self._writer.emit(
                EventType.APPROVAL_RESOLVED,
                {
                    "token": token,
                    "step_id": step_id,
                    "applied": True,
                    "duplicate": False,
                    "decision": decision,
                },
                run_id=run_id,
            )
            # 拒绝不是恢复：`reject` 之后 run 该不该结束由调用方决定（Session 会置 skipped +
            # failed）。这里替它写一条 `run.resumed` 等于说"任务又跑起来了"，是假事实。
            if decision != "reject":
                self._writer.emit(
                    EventType.RUN_RESUMED,
                    {"from_seq": self._writer.world.seq},
                    run_id=run_id,
                )
            return ApprovalResolution.APPLIED

    # ----------------------------------------------------------------- read --
    def pending(self, run_id: str) -> dict[str, Any] | None:
        """当前挂起的审批（副本），没有则 None。

        过期与否由调用方按 `expires_at` 判断：本方法只回放事实，不做策略。
        """
        approval = self._approval_of(run_id)
        return None if approval is None else dict(approval)

    # --------------------------------------------------------------- helper --
    def _step_for_token(self, run_id: str, token: str) -> str:
        """从审批请求事实里找回 token 对应的 step（approval 清空后仍可审计）。"""
        for event in reversed(self._writer.store.read(run_id=run_id)):
            if event.type is EventType.APPROVAL_REQUESTED and event.payload.get("token") == token:
                return str(event.payload.get("step_id") or "")
        return ""

    def _approval_direct(self, run_id: str) -> dict[str, Any] | None:
        """绕过可 patch 的 _approval_of，直接读投影中的审批（CAS 复查用）。"""
        run = self._writer.world.runs.get(run_id)
        return None if run is None else run.approval

    def _approval_of(self, run_id: str) -> dict[str, Any] | None:
        run = self._writer.world.runs.get(run_id)
        return None if run is None else run.approval
