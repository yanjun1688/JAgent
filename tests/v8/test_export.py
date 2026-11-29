"""M6 导出投影（W4）：一页结论 + 五段式证据包——纯投影，零写、零模型。

诚实边界（模块规格 M6）：脱敏走 M3 唯一实现（工具边界已脱敏 + 导出层对成文
再过一遍 PII 规则兜底）；凭据永不入导出物（PRD 铁律 10）；覆盖说明 W4 =
执行面（已执行 / 因失败未执行 / 未执行）——"未探索区域"（资产差集）随 W5
知识索引升级，此处如实标注。
"""

from __future__ import annotations

import json
from pathlib import Path

from jagent.contracts import Budget, IntentType, Plan, RunStatus, Step, Verify
from jagent.contracts import RedactRules, PiiPattern
import re

from jagent.export import build_export

RUN_ID = "run_x"
TOKEN = "tok-123-secret"
PHONE = "13812345678"
ORDER = "ORD-1001"

_RULES = RedactRules(
    pii_patterns=(PiiPattern(name="cn_mobile", regex=re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")),),
    pii_fields=frozenset({"phone"}),
)


def _plan_event(steps: list[dict]) -> dict:
    return {"type": "plan.frozen", "payload": {"plan": {"steps": steps}, "plan_hash": "h", "version": 1}}


def _started_event() -> dict:
    return {
        "type": "run.started",
        "payload": {"run_id": RUN_ID, "kind": "execute", "env": {"git_commit": "abc1234", "config_hash": "cfg"}},
    }


def _finished(step_id: str, *, status: str = "ok", observations: dict | None = None, artifacts: tuple = ()) -> dict:
    return {
        "type": "step.finished",
        "payload": {
            "step_id": step_id,
            "status": status,
            "artifact_refs": list(artifacts),
            "observations": observations or {},
            "error_code": None if status == "ok" else "upstream_5xx",
            "error_message": None if status == "ok" else "接口返回 500",
        },
    }


def _journey_events() -> list[dict]:
    steps = [
        {"id": "probe", "tool": "http.read", "args": {"method": "GET", "path": "/orders"}, "gated": False},
        {"id": "create", "tool": "http.write", "args": {"method": "POST", "path": "/orders", "body": '{"item":"A"}'}, "gated": True},
        {"id": "confirm", "tool": "http.read", "args": {"method": "GET", "path": f"/orders/{ORDER}"}, "gated": False},
    ]
    return [
        _started_event(),
        _plan_event(steps),
        _finished("probe", observations={"status": 200, "body": json.dumps({"phone": PHONE})}),
        _finished("create", status="failed"),
        {"type": "run.failed", "payload": {"reason": "deterministic:create"}},
    ]


def test_one_pager_has_verdict_attention_and_coverage(tmp_path: Path) -> None:
    """Given 一次失败的旅程 run，When 生成一页结论，
    Then 总评 / 关注项（失败步） / 覆盖说明（已执行 + 因失败未执行） / 依据分层齐备。"""
    bundle = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    page = bundle.one_pager
    assert "一页结论" in page and RUN_ID in page
    assert "失败" in page and "create" in page and "接口返回 500" in page
    assert "已执行" in page and "因失败未执行" in page
    assert "confirm" in page  # 计划声明但未执行的步，如实列出
    assert "合同证据" in page and "仅执行" in page


def test_evidence_package_has_five_sections(tmp_path: Path) -> None:
    """Given 同一 run，When 生成证据包，Then 五段标题齐全，逐步记录带冻结 args
    与产物引用，复现指引不含凭据。"""
    events = _journey_events()
    events.append({"type": "artifact.written", "payload": {"artifact_id": "art_1", "sha256": "s", "bytes": 3}})
    events[-2] = _finished("create", status="failed", artifacts=("art_1",))
    bundle = build_export(tmp_path, events, RUN_ID, _RULES, Budget())
    pack = bundle.evidence_package
    for section in ("目标与环境", "结论与依据", "逐步执行记录", "覆盖说明", "复现指引"):
        assert section in pack, section
    assert '"method": "POST"' in pack or '"method":"POST"' in pack  # 冻结 args 原样
    assert "art_1" in pack  # 产物引用可回查
    assert TOKEN not in pack
    assert "不含凭据" in pack or "凭据" in pack


def test_export_never_leaks_credentials_or_pii(tmp_path: Path) -> None:
    """Given 观测里已被工具边界脱敏的 PII + 环境档案备注里混进手机号，
    When 导出，Then 全文零凭据/零 PII（导出层再过一遍规则兜底——防御纵深）。"""
    from jagent.environments import AuthSpec, EnvRecord, save_environment

    save_environment(
        tmp_path,
        EnvRecord(
            env_id="demo",
            name="备注泄漏环境",
            base_url="https://demo.example.com",
            auth=AuthSpec(type="bearer", value=TOKEN),
            note=f"值班联系 {PHONE}",
        ),
    )
    bundle = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    full = bundle.one_pager + bundle.evidence_package
    assert TOKEN not in full, "凭据永不入导出物（铁律 10）"
    assert PHONE not in full, "PII 兜底脱敏"
    assert "值班联系" in full  # 上下文保留，只有值被掩


def test_coverage_splits_executed_failed_pending(tmp_path: Path) -> None:
    """Given 计划 3 步、执行 2 步（1 失败）、run failed，When 导出，
    Then 覆盖三分类机械可算：已执行 2、因失败未执行含 confirm。"""
    bundle = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    pack = bundle.evidence_package
    assert "已执行 2/3" in pack
    assert "因失败未执行：confirm" in pack


def test_export_is_idempotent(tmp_path: Path) -> None:
    """Given 同一事件流算两遍，When 对照，Then 幂等一致（纯投影可复算）。"""
    first = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    second = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    assert first == second


def test_standards_verdicts_appear_in_evidence_package(tmp_path: Path) -> None:
    """Given 标准库有 active 标准且事件流可判定，When 导出，
    Then 证据包"结论与依据"带标准命中明细（评估事实，措辞不带"已验证"）。"""
    from jagent.standards import StandardAssertion, StandardRecord, save_standard

    save_standard(
        tmp_path,
        StandardRecord(
            standard_id="probe_200",
            env_id="demo",
            scene="探针可达",
            business="探针返回 200",
            assertion=StandardAssertion(predicate="status_eq", step_id="probe", expected=200),
            source_run_id="run_src",
        ),
    )
    bundle = build_export(tmp_path, _journey_events(), RUN_ID, _RULES, Budget())
    assert "探针可达" in bundle.evidence_package
    assert "hit" in bundle.evidence_package
    assert "已验证" not in bundle.evidence_package


# --------------------------------------------------------------------------- #
# API 端点（真旅程 run）
# --------------------------------------------------------------------------- #


def test_api_export_endpoint(tmp_path: Path) -> None:
    """Given 旅程 run 走完，When GET /api/runs/{id}/export，
    Then 双文档可取；不存在的 run 是 404。"""
    import httpx
    from jagent.api import create_app
    from jagent.environments import AuthSpec, EnvRecord, save_environment, set_active
    from jagent.wiring import BuildOptions, build_app
    from tests.support import DraftPlanner, FixedRouter
    from starlette.testclient import TestClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/orders" and request.method == "POST":
            return httpx.Response(201, json={"order_id": ORDER, "status": "PAID"})
        return httpx.Response(200, json={"status": "PAID"})

    class Planner:
        draft_capable = True

        def plan(self, **kwargs: object) -> Plan:
            contract = Verify(postcondition="observation_present", params={"name": "status"})
            return Plan(
                steps=(
                    Step(id="probe", tool="http.read", args={"method": "GET", "path": "/orders"}, verify=contract),
                    Step(id="create", tool="http.write", args={"method": "POST", "path": "/orders", "body": "{}"}, gated=True),
                    Step(id="confirm", tool="http.read", args={"method": "GET", "path": f"/orders/{ORDER}"}, verify=contract),
                ),
            )

    class Model:
        def complete(self, *, system: str = "", prompt: str = "", temperature: float = 0.0):
            from jagent.ports import ModelReply

            if "收尾总结者" in system:
                return ModelReply(text="完成。")
            raise AssertionError(system[:40])

    save_environment(
        tmp_path,
        EnvRecord(
            env_id="demo",
            name="演示环境",
            base_url="https://demo.example.com",
            auth=AuthSpec(type="bearer", value=TOKEN),
        ),
    )
    set_active(tmp_path, "demo")
    app_obj = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([Planner().plan()]),
            router=FixedRouter(IntentType.EXECUTE),
            model=Model(),
            http_transport=httpx.MockTransport(handler),
        ),
    )
    try:
        api = create_app(root=tmp_path, app=app_obj)
        with TestClient(api) as test_client:
            first = app_obj.session.handle_turn("下个单")
            assert first.status is RunStatus.WAITING_HUMAN
            app_obj.session_for_run(first.run_id).resume_run(first.run_id, "approve")
            run_id = first.run_id
            response = test_client.get(f"/api/runs/{run_id}/export")
            assert response.status_code == 200
            body = response.json()
            assert body["run_id"] == run_id
            assert "一页结论" in body["one_pager"] and "证据包" in body["evidence_package"]
            assert TOKEN not in json.dumps(body)
            assert test_client.get("/api/runs/ghost/export").status_code == 404
    finally:
        app_obj.close()
