"""M7 知识档案投影（W5，v5 设计 / 教材第 5 篇"文件系统即记忆"对齐）。

用户三次修正的落点：① v2 检索引擎撤回（knowledge.db/FTS5/search API/注入），
知识 = 数据根 markdown 文件；② 索引与内容分离、按需加载（纸质书籍索引方式）；
③ 章 = 单接口（描述 + 断言 + 探测摘要一行），索引头 = 接口简要描述行。
断言来源 = 用户裁决 A：标准实体加可选 path 字段，章节自动引用关联标准。

信任与纪律：knowledge/ 目录是**投影产物**（删除不伤真相，重建即恢复——I1）；
描述权威在章节文件（人工编辑 > 标准业务表达 > 机械推导，D-065 往返纪律）；
模型解读不进知识文件（I8）；入文件前过 M3 脱敏。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

from jagent.adapters.http_tools import http_tool_bundles
from jagent.adapters.knowledge_tools import knowledge_read_bundle
from jagent.contracts import Budget, IntentType, Plan, PiiPattern, RedactRules, RunStatus, Step, Verify
from jagent.environments import ResolvedEnvironment
from jagent.export import build_export
from jagent.harness.registry import ToolRegistry
from jagent.knowledge import chapter_filename, coverage, update_env

PHONE = "13812345678"
ORDER = "ORD-1001"

_RULES = RedactRules(
    pii_patterns=(PiiPattern(name="cn_mobile", regex=re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")),),
    pii_fields=frozenset({"phone"}),
)


def _http_finished(step_id: str, *, method: str, path: str, env_id: str, status: int, body: str) -> dict:
    """step.finished 的等价 dict：观测含 M2 注入的 env_id/method/path（W5 微补后形状）。"""
    return {
        "type": "step.finished",
        "payload": {
            "step_id": step_id,
            "status": "ok",
            "artifact_refs": [],
            "observations": {
                "ok": True,
                "status": status,
                "method": method,
                "path": path,
                "env_id": env_id,
                "url": f"https://demo.example.com{path}",
                "body": body,
            },
        },
    }


def _demo_events() -> list[dict]:
    return [
        _http_finished("probe", method="GET", path="/users", env_id="demo", status=200, body=json.dumps({"phone": PHONE})),
        _http_finished("create", method="POST", path="/users", env_id="demo", status=201, body="{}"),
        _http_finished("get_user", method="GET", path="/users/{id}", env_id="demo", status=200, body="{}"),
        _http_finished("order", method="POST", path="/orders", env_id="demo", status=500, body="boom"),
    ]


def _legacy_events() -> list[dict]:
    """历史 run：观测没有 env_id（W1–W4 时代）。"""
    return [
        _http_finished("probe", method="GET", path="/legacy", env_id="", status=200, body="{}"),
    ]


# --------------------------------------------------------------------------- #
# 投影：章节生成 / 索引派生 / 命名
# --------------------------------------------------------------------------- #


def test_chapter_filename_is_deterministic_slug() -> None:
    """Given 方法与路径，When 派生章节文件名，Then 确定性 slug（页码 = 定位符）。"""
    assert chapter_filename("POST", "/users") == "post-users.md"
    assert chapter_filename("GET", "/users/{id}") == "get-users-id.md"
    assert chapter_filename("GET", "/") == "get-root.md"


def test_update_env_writes_chapters_and_index(tmp_path: Path) -> None:
    """Given 带 env_id 的探测事件，When 更新投影，
    Then 每个单接口一章（描述/断言/探测摘要），索引一行一条简要描述；PII 入档前脱敏。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    book = tmp_path / "knowledge" / "demo"
    assert (book / "index.md").is_file()
    assert (book / "post-users.md").is_file()
    assert (book / "get-users-id.md").is_file()
    assert (book / "post-orders.md").is_file()

    index = (book / "index.md").read_text(encoding="utf-8")
    assert "POST /users" in index and "post-users.md" in index
    assert "500" in index  # 失败探测也是资产知识（404/500 一样入档）

    chapter = (book / "post-users.md").read_text(encoding="utf-8")
    assert "描述" in chapter
    assert PHONE not in chapter  # 入文件前过脱敏规则（防御纵深）
    assert "500" in (book / "post-orders.md").read_text(encoding="utf-8")


def test_legacy_events_without_env_are_skipped(tmp_path: Path) -> None:
    """Given 历史事件（无 env_id），When 更新投影，Then 不归档（诚实优于猜测）。"""
    update_env(tmp_path, _legacy_events(), "demo", _RULES)
    book = tmp_path / "knowledge" / "demo"
    assert not (book / "get-legacy.md").exists()


def test_update_is_idempotent(tmp_path: Path) -> None:
    """Given 同一事件流更新两遍，When 逐字节对照，Then 幂等一致（纯投影可复算）。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    first = {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "knowledge" / "demo").iterdir()}
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    second = {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "knowledge" / "demo").iterdir()}
    assert first == second


# --------------------------------------------------------------------------- #
# 描述权威与往返不变量（D-065 memory.md 先例）
# --------------------------------------------------------------------------- #


def test_manual_description_and_assertions_survive_rebuild(tmp_path: Path) -> None:
    """Given 人改了章节描述行 + 手写了一条断言，When 重建投影，
    Then 两处人工痕迹原样保留（文件即权威），索引跟着新描述重排。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    chapter = tmp_path / "knowledge" / "demo" / "post-users.md"
    text = chapter.read_text(encoding="utf-8")
    text = text.replace("描述：", "描述：用户增删改查接口之创建入口——", 1)
    text = text.replace("探测：", "- 手写断言：必须鉴权\n探测：", 1)
    chapter.write_text(text, encoding="utf-8")

    update_env(tmp_path, _demo_events(), "demo", _RULES)
    rebuilt = chapter.read_text(encoding="utf-8")
    assert "用户增删改查接口之创建入口" in rebuilt
    assert "手写断言：必须鉴权" in rebuilt
    index = (tmp_path / "knowledge" / "demo" / "index.md").read_text(encoding="utf-8")
    assert "用户增删改查接口之创建入口" in index  # 索引跟着新描述重排


def test_standard_business_phrase_becomes_description(tmp_path: Path) -> None:
    """Given 标准库有该接口的 active 标准（裁决 A：可选 path 字段），When 更新投影，
    Then 章节描述优先取标准的业务表达（用户确认过的人话），断言节引用 standard_id。"""
    from jagent.standards import StandardAssertion, StandardRecord, save_standard

    save_standard(
        tmp_path,
        StandardRecord(
            standard_id="users_200",
            env_id="demo",
            scene="用户接口可达",
            business="用户列表返回 200",
            assertion=StandardAssertion(predicate="status_eq", step_id="probe", expected=200),
            source_run_id="run_src",
            path="/users",
        ),
    )
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    chapter = (tmp_path / "knowledge" / "demo" / "post-users.md").read_text(encoding="utf-8")
    assert "用户列表返回 200" in chapter
    assert "users_200" in chapter
    index = (tmp_path / "knowledge" / "demo" / "index.md").read_text(encoding="utf-8")
    assert "用户列表返回 200" in index


# --------------------------------------------------------------------------- #
# 覆盖差集（W4 导出升级的数据源）
# --------------------------------------------------------------------------- #


def test_coverage_splits_known_touched_unexplored(tmp_path: Path) -> None:
    """Given 已建档 4 个接口、某 run 只触及 2 个，When 算差集，
    Then 未探索 = 已知 - 触及（文案不冒充资产全集）。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    touched_events = [
        _http_finished("a", method="GET", path="/users", env_id="demo", status=200, body="{}"),
        _http_finished("b", method="POST", path="/users", env_id="demo", status=201, body="{}"),
    ]
    result = coverage(tmp_path, "demo", touched_events)
    assert set(result["touched"]) == {"GET /users", "POST /users"}
    assert "GET /users/{id}" in result["unexplored"]
    assert "POST /orders" in result["unexplored"]


# --------------------------------------------------------------------------- #
# knowledge.read 工具（先索引后章节，按需加载）
# --------------------------------------------------------------------------- #


def _knowledge_registry(tmp_path: Path) -> ToolRegistry:
    """装配只读工具；事件源 = 直接给投影喂夹具事件（测试不打真 store）。

    knowledge.read 语义是"读当前绑定环境"的档案——夹具先绑定 demo 环境。
    """
    from jagent.adapters.knowledge_tools import KnowledgeReader
    from jagent.environments import AuthSpec, EnvRecord, save_environment, set_active

    save_environment(
        tmp_path,
        EnvRecord(
            env_id="demo",
            name="演示环境",
            base_url="https://demo.example.com",
            auth=AuthSpec(type="none"),
        ),
    )
    set_active(tmp_path, "demo")
    reader = KnowledgeReader(root=tmp_path, redact_rules=_RULES, load_events=lambda: _demo_events())
    return ToolRegistry([knowledge_read_bundle(reader)])


def test_knowledge_read_returns_index_then_chapter(tmp_path: Path) -> None:
    """Given 已建档，When 无参调用，Then 返回索引页；带 file 参数，Then 返回章节。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    registry = _knowledge_registry(tmp_path)

    index = registry.call("knowledge.read", {}, workspace=tmp_path)
    assert index.ok and "POST /users" in index.data["content"]

    chapter = registry.call("knowledge.read", {"file": "post-users.md"}, workspace=tmp_path)
    assert chapter.ok and "描述" in chapter.data["content"]

    assert registry.get("knowledge.read").side_effect.value == "none"


def test_knowledge_read_rejects_escape_and_missing(tmp_path: Path) -> None:
    """Given 路径逃逸（invalid_args）/ 不存在的章节（not_found），When 调用，
    Then 逐条诚实拒绝，一个字都不泄。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    registry = _knowledge_registry(tmp_path)
    for args in ({"file": "../events.db"}, {"file": "/etc/passwd"}, {"file": "sub/x.md"}):
        result = registry.call("knowledge.read", args, workspace=tmp_path)
        assert not result.ok and result.error_code == "invalid_args", args
    missing = registry.call("knowledge.read", {"file": "no-such.md"}, workspace=tmp_path)
    assert not missing.ok and missing.error_code == "not_found"


def test_knowledge_read_without_archive_is_honest(tmp_path: Path) -> None:
    """Given 已绑定环境但还没有任何探测（未建档），When 调用，
    Then 确定性结果说明现状，不假装有知识。"""
    from jagent.adapters.knowledge_tools import KnowledgeReader

    _knowledge_registry(tmp_path)  # 绑定 demo（与生产语义一致）
    empty_reader = KnowledgeReader(root=tmp_path, redact_rules=_RULES, load_events=lambda: [])
    empty_registry = ToolRegistry([knowledge_read_bundle(empty_reader)])
    result = empty_registry.call("knowledge.read", {}, workspace=tmp_path)
    assert not result.ok and result.error_code == "not_found"
    assert "档案" in result.error_message


def test_knowledge_read_triggers_rematerialization(tmp_path: Path) -> None:
    """Given 知识文件被人删了，When knowledge.read，
    Then 投影再物化后照常返回（读触发按需重建——教材按需加载的机械实现）。"""
    registry = _knowledge_registry(tmp_path)
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    for p in (tmp_path / "knowledge" / "demo").iterdir():
        p.unlink()
    result = registry.call("knowledge.read", {}, workspace=tmp_path)
    assert result.ok and "POST /users" in result.data["content"]


# --------------------------------------------------------------------------- #
# 覆盖差集升级 W4 导出（书存在才升级）
# --------------------------------------------------------------------------- #


def test_export_coverage_upgrades_when_book_exists(tmp_path: Path) -> None:
    """Given 已建档且导出带 env_id，When 生成证据包，
    Then 覆盖块含"未探索区域"（已知路径中本次未触及）；无书时保持执行面。"""
    update_env(tmp_path, _demo_events(), "demo", _RULES)
    touched = [
        _http_finished("a", method="GET", path="/users", env_id="demo", status=200, body="{}"),
        {"type": "run.started", "payload": {"run_id": "run_x", "kind": "execute", "env": {"git_commit": "c", "config_hash": "h"}}},
        {"type": "run.failed", "payload": {"reason": "deterministic:a"}},
    ]
    bundle = build_export(tmp_path, touched, "run_x", _RULES, Budget(), env_id="demo")
    assert "未探索区域" in bundle.evidence_package
    assert "GET /users/{id}" in bundle.evidence_package

    bare = build_export(tmp_path, touched, "run_x", _RULES, Budget(), env_id=None)
    assert "已知路径中本次未触及" not in bare.evidence_package  # 无书 → 保持执行面覆盖


# --------------------------------------------------------------------------- #
# M2 微补：http 工具 data 带 env_id/method/path（知识按环境建书的前提）
# --------------------------------------------------------------------------- #


def test_http_tool_data_carries_env_identity(tmp_path: Path) -> None:
    """Given 绑定环境的 http.read 调用，When 读观测 data，
    Then env_id/method/path 在场——知识投影按环境归档的锚点。"""
    resolved = ResolvedEnvironment(
        env_id="demo",
        base_url="https://demo.example.com",
        headers={},
        tls_allow_self_signed=False,
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    registry = ToolRegistry(http_tool_bundles(resolved, Budget(), _RULES, transport=transport))
    result = registry.call("http.read", {"method": "GET", "path": "/orders"}, workspace=".")
    assert result.ok
    assert result.data["env_id"] == "demo"
    assert result.data["method"] == "GET"
    assert result.data["path"] == "/orders"


# --------------------------------------------------------------------------- #
# API 端点（真旅程 run 产生带 env_id 的观测，投影对真实事件流归档）
# --------------------------------------------------------------------------- #


def test_api_knowledge_endpoints(tmp_path: Path) -> None:
    """Given 旅程 run 走完（观测带 env_id），When 知识三端点，
    Then 索引含接口词条、章节可取、差集可算；未知章节 404。"""
    import httpx as httpx_mod
    from jagent.api import create_app
    from jagent.environments import AuthSpec, EnvRecord, save_environment, set_active
    from jagent.wiring import BuildOptions, build_app
    from tests.support import DraftPlanner, FixedRouter
    from starlette.testclient import TestClient

    def handler(request: httpx_mod.Request) -> httpx_mod.Response:
        return httpx_mod.Response(200, json={"status": "PAID"})

    class Planner:
        draft_capable = True

        def plan(self, **kwargs: object) -> Plan:
            contract = Verify(postcondition="observation_present", params={"name": "status"})
            return Plan(
                steps=(
                    Step(id="probe", tool="http.read", args={"method": "GET", "path": "/users"}, verify=contract),
                    Step(
                        id="create",
                        tool="http.write",
                        args={"method": "POST", "path": "/orders", "body": "{}"},
                        gated=True,
                    ),
                    Step(
                        id="confirm",
                        tool="http.read",
                        args={"method": "GET", "path": "/orders"},
                        verify=contract,
                    ),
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
            auth=AuthSpec(type="none"),
        ),
    )
    set_active(tmp_path, "demo")
    app_obj = build_app(
        tmp_path,
        options=BuildOptions(
            planner=DraftPlanner([Planner().plan()]),
            router=FixedRouter(IntentType.EXECUTE),
            model=Model(),
            http_transport=httpx_mod.MockTransport(handler),
        ),
    )
    try:
        api = create_app(root=tmp_path, app=app_obj)
        with TestClient(api) as test_client:
            first = app_obj.session.handle_turn("测一下用户和下单")
            assert first.status is RunStatus.WAITING_HUMAN
            app_obj.session_for_run(first.run_id).resume_run(first.run_id, "approve")

            page = test_client.get("/api/knowledge").json()
            assert page["env_id"] == "demo"
            assert "GET /users" in page["index"] and "POST /orders" in page["index"]
            assert "get-users.md" in page["chapters"]

            chapter = test_client.get("/api/knowledge/demo/get-users.md")
            assert chapter.status_code == 200 and "描述" in chapter.json()["content"]

            coverage_view = test_client.get(f"/api/knowledge/coverage?env_id=demo&run_id={first.run_id}").json()
            assert coverage_view["touched"] and coverage_view["unexplored"] == []

            assert test_client.get("/api/knowledge/demo/evil.md").status_code == 404
    finally:
        app_obj.close()
