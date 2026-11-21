"""审批恢复到终态后的 R2 收尾投递（D-042 / D-044 口径）——用户报告 2026-11-21 复现。

症状：需要人工裁决的任务，裁决（approve）完成后没有总结——用户不知道任务做完没有。

根因定位（本文件只钉期望行为，修复另做）：``Session._execute`` 直达终态的路径会走
``_report_delivery``（模型复述 + ``advice.delivered{mode:"report"}`` 事件 +
``TurnOutcome.delivery``），而 ``resume_run`` 的终态返回只回 ``result.summary``
模板文本——不发收尾投递事件、不带 delivery。D-044（92c8b9c）只把收尾接进了
首次执行路径，审批恢复路径漏接；现有 e2e 审批测试只断言 status 与 run 终态，
没人断言总结，所以离线一直绿。

模板模式（无模型）下 ``build_run_delivery`` 返回 verified 模板 Delivery，
因此期望行为不依赖模型，本测试离线可复现。
"""

from __future__ import annotations

from jagent.contracts import EventType, Plan, Step, Verify
from jagent.wiring import build_app


def _gated_plan() -> Plan:
    return Plan(
        steps=(
            Step(
                id="write",
                tool="fs.write",
                args={"path": "out.txt", "content": "hi"},
                verify=Verify("ok", needs=("ok",)),
                gated=True,
            ),
        )
    )


def test_approved_resume_to_completed_emits_report_delivery(tmp_path):
    """approve → resume → completed 之后必须有 R2 收尾投递（与首次执行路径同契约）。"""

    app = build_app(tmp_path)
    out = app.runner.start_and_run(_gated_plan())
    assert out.status == "waiting_human"

    resumed = app.session.resume_run(out.run_id, "approve")

    assert resumed.status == "answered"
    assert app.world.runs[out.run_id].status == "completed"

    # 契约一（事件流）：终态后发 advice.delivered{mode:"report"}——
    # 首次执行路径有这条事件（_report_delivery），恢复路径当前缺失。
    reports = [
        event
        for event in app.store.read()
        if event.type is EventType.ADVICE_DELIVERED and event.payload.get("mode") == "report"
    ]
    assert reports, (
        "审批恢复到终态后没有收尾投递（advice.delivered{mode:'report'}）——"
        "用户裁决完成之后拿不到任何总结，不知道任务是否完成"
    )

    # 契约二（API 面）：_turn_payload 的 message/delivery 由 TurnOutcome 带出，
    # 恢复路径的返回同样要携带 delivery（当前为 None）。
    assert resumed.delivery is not None, "resume_run 的 TurnOutcome 没有携带 delivery"

    app.close()
