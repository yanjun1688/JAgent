"""v8 架构符合性 · 结构 / 事件枚举级断言（只读、无模型、无网络、< 1s）。

只断言三件事：
1. 16 个组件各有一个家（§0.1 的 15 个框 + Session；合规闸门已随 D-061 退役）；
2. 分层边界：`harness/` 不碰模型/agent，`agent/` 不写事件；
3. 事件词表：架构 §3.2 的事件都在 `contracts.EventType` 里，且都有 emit 点。

历史：早期 conformance 报告中的 G-01/G-02/G-10 三个缺口已修复并 re-baseline
（D-001 / D-033；`step.invalidated` 已在 session.py 与 reconcile.py emit），
不再是 xfail。时点快照见 `docs/jagent-v8-conformance.md`（已标记过时，非现行规格）。

用法：.venv\\Scripts\\python.exe -m pytest tests/v8_arch -q
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import re
from dataclasses import fields


from jagent.contracts import (
    POSTCONDITION_PARAMS,
    REQUIRED_FIELDS,
    EventType,
    Provenance,
    ToolSpec,
    Verify,
    is_trusted_observation,
    postcondition_observations,
)
from jagent.harness.contract_snapshot import _contract
from jagent.harness.registry import build_default_registry

JAGENT = pathlib.Path(__file__).resolve().parents[2] / "jagent"

#: §0.1 的 15 个框 + §0.2 的 Session（合规闸门随 D-061 退役）。
#: 注：Clarify Loop 的实现已拆到 planner 的内部模块 planning/modes.py；
#: Propose 是独立的 agent/propose.py（E4/E19），不再由 planner 认领。
COMPONENTS: dict[str, str] = {
    "1 Router": "agent/router.py",
    "2 Clarify Loop": "agent/planning/modes.py",
    "3 Propose": "agent/propose.py",
    "4 输出建议": "agent/delivery.py",
    "5 Planner": "agent/planner.py",
    "6 Executor": "harness/executor.py",
    "7 Verifier": "harness/verify.py",
    "8 失败分类器": "harness/classify.py",
    "9 Repair·Replan": "harness/repair.py",
    "10 Reporter": "harness/report.py",
    "11 人工确认中心": "harness/human.py",
    "12 Event Log": "harness/store.py",
    "13 Artifact Store": "harness/artifacts.py",
    "14 State Machine": "harness/statemachine.py",
    "15 Tool Registry": "harness/registry.py",
    "16 Session": "app/session.py",
}

#: §3.2「最小事件集」的规格子集断言（现 22 名成员，单向超集检查 implementation >= SPEC_VOCAB）。
SPEC_VOCAB: frozenset[str] = frozenset(
    {
        "intent.routed",
        "clarify.asked",
        "slot.updated",
        "plan.proposed",
        "plan.frozen",
        "step.started",
        "step.finished",
        "artifact.written",
        "step.verified",
        "failure.classified",
        "plan.amended",
        "approval.requested",
        "approval.received",
        "run.suspended",
        "run.resumed",
        "run.cancelled",
        "step.fingerprinted",
        "report.rendered",
        "advice.delivered",
        "memory.proposed",
        "memory.resolved",
        "model.called",
    }
)


def _sources() -> dict[pathlib.Path, str]:
    # utf-8-sig：`jagent/{__init__,app/__init__,harness/__init__}.py` 带 BOM，
    # 用 utf-8 读出来首字符是 U+FEFF，ast.parse 会直接 SyntaxError。
    return {p: p.read_text(encoding="utf-8-sig") for p in JAGENT.rglob("*.py")}


def _emit_sites(et: EventType) -> list[str]:
    """`EventType.X` 在「可能 emit」的文件里出现的位置。

    排除 contracts（定义）、fold（归约）、statemachine（只有一句死代码）——
    这三处出现 `EventType.X` 不构成"写了一条 X"。
    """
    skip = {"contracts.py", "fold.py", "statemachine.py"}
    hits: list[str] = []
    for path, text in _sources().items():
        if path.name in skip:
            continue
        for match in re.finditer(r"EventType\." + et.name + r"\b", text):
            line = text[: match.start()].count("\n") + 1
            hits.append(f"{path.relative_to(JAGENT.parent).as_posix()}:{line}")
    return hits


# --------------------------------------------------------------------------- #
# 1. 组件齐全
# --------------------------------------------------------------------------- #


def test_components_each_have_a_home() -> None:
    missing = [f"{name} -> jagent/{rel}" for name, rel in COMPONENTS.items() if not (JAGENT / rel).is_file()]
    assert not missing, f"规格里的组件没有实现文件：{missing}"
    assert len(COMPONENTS) == 16, "15 个框 + Session = 16，不多不少"


# --------------------------------------------------------------------------- #
# 2. 分层边界
# --------------------------------------------------------------------------- #


def test_harness_never_imports_agent_or_a_model_client() -> None:
    """`harness/` 是确定性内核：不认模型、不认 agent、不直连网络（§0 分层）。

    注意用 `is_relative_to(harness_root)` 覆盖子包：只看 `path.parent.name == "harness"`
    会漏掉子目录里的文件（曾经的 `harness/ext/` 停车场已在 G-23 清空，但判据仍要对）。
    """
    forbidden = (".agent", "agent.", "httpx", "openai", "anthropic", "requests")
    harness_root = JAGENT / "harness"
    offenders: list[str] = []
    for path, text in _sources().items():
        if not path.is_relative_to(harness_root):
            continue
        for node in ast.walk(ast.parse(text)):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                if any(token in module for token in forbidden):
                    offenders.append(f"{path.name}:{node.lineno} -> {module}")
    assert not offenders, f"harness 越界依赖模型/网络/agent：{offenders}"


def test_agent_layer_never_writes_events() -> None:
    """`agent/` 只产出判定与文本，落盘由 Session/Writer 负责（§3.2「谁写」列）。"""
    offenders = [
        p.name for p, t in _sources().items() if p.parent.name == "agent" and ("EventType" in t or "writer.emit" in t)
    ]
    assert not offenders, f"agent 层直接写事件：{offenders}"


def test_run_identity_reads_go_through_payload_accessor() -> None:
    """B10：事件 run 身份只能从 payload 读，禁止绕过 payload_run_id 直读列。

    run_id 列已删除；任何第二份身份副本都会重新引入 B10 的分叉。
    """
    offenders: list[str] = []
    for path, text in _sources().items():
        for match in re.finditer(r"\b(?:event|draft|e)\.run_id\b", text):
            line = text[: match.start()].count("\n") + 1
            offenders.append(f"{path.relative_to(JAGENT.parent).as_posix()}:{line}")
    assert not offenders, f"绕过 payload_run_id 直读 run_id 列：{offenders}"


def test_planner_port_matches_real_calls() -> None:
    """PlannerPort 必须描述真实调用形状，不能靠 Any 掩盖参数漂移。"""
    from jagent.ports import PlannerPort

    params = set(inspect.signature(PlannerPort.plan).parameters)
    expected = {"self", "decision", "slots", "tools", "text", "feedback", "attempt", "turns", "memory"}
    assert params == expected, f"PlannerPort 与实际调用不一致：{params ^ expected}"


def test_session_planner_is_typed_as_the_port() -> None:
    """SessionDeps.planner 用具体 Port，漂移必须被 mypy 拦住而不是运行时炸。"""
    from typing import Any, get_type_hints

    from jagent.app.session import SessionDeps
    from jagent.ports import PlannerPort

    assert get_type_hints(SessionDeps)["planner"] is PlannerPort
    assert get_type_hints(SessionDeps)["planner"] is not Any


def test_world_lock_is_internal_to_the_write_path() -> None:
    """除写路径内部外，任何组件不得直接拿 World.lock。"""
    offenders: list[str] = []
    for path, text in _sources().items():
        if path.name not in {"fold.py", "writer.py", "human.py", "session.py", "wiring.py"} and ".world.lock" in text:
            offenders.append(path.relative_to(JAGENT.parent).as_posix())
    session_source = (JAGENT / "app/session.py").read_text(encoding="utf-8-sig")
    assert "with self.writer.commit(), self.world.lock:" in session_source
    assert "with self.world.lock:" not in session_source
    assert not offenders, f"World.lock 越过写路径：{offenders}"


def test_reload_goes_through_the_write_gate() -> None:
    source = (JAGENT / "wiring.py").read_text(encoding="utf-8-sig")
    reload_body = source[source.index("    def reload(") : source.index("    def close(")]
    assert "writer.commit()" in reload_body
    assert reload_body.index("writer.commit()") < reload_body.index("self.world =")


def test_every_run_scoped_emit_carries_expected_seq() -> None:
    """非终态 run 事件也必须带 CAS 前提，否则跨进程终态可被越过。"""
    source = (JAGENT / "harness/writer.py").read_text(encoding="utf-8-sig")
    assert "run_scoped =" in source
    assert "expected_seq = self.store.max_seq() if run_scoped else None" in source
    assert "authoritative = self._authoritative_projection() if needs_authority or attempt else None" in source


def test_api_reads_from_world_snapshot_not_live_projection() -> None:
    """线程池里的 GET 不能遍历 live World，必须取快照。"""
    source = (JAGENT / "api/app.py").read_text(encoding="utf-8-sig")
    assert "app_obj.world.runs" not in source
    assert source.count("app_obj.world.snapshot()") >= 7


def test_store_reads_use_a_separate_connection() -> None:
    """UI 读不能与写入共用 sqlite 连接，否则会看到未提交批次。"""
    source = (JAGENT / "harness/store.py").read_text(encoding="utf-8-sig")
    read_start = source.index("    def read(")
    read_end = source.index("    def _verify_chain(")
    body = source[read_start:read_end]
    assert "self._read_conn.execute" in body
    assert "self._conn.execute" not in body
    assert "self._conn.execute" in source[source.index("    def max_seq(") :]


def test_tool_registry_is_immutable_at_runtime() -> None:
    """工具表只能在装配期由 bundles 构造，生产代码不得有 add/replace。"""
    offenders: list[str] = []
    for path, text in _sources().items():
        if path.name == "registry.py":
            continue
        if "registry.add(" in text or ".replace(" in text and "ToolRegistry" in text:
            offenders.append(path.relative_to(JAGENT.parent).as_posix())
    registry_source = (JAGENT / "harness/registry.py").read_text(encoding="utf-8-sig")
    assert "def add(" not in registry_source
    assert "def replace(" not in registry_source
    assert "class ToolBundle" in registry_source
    assert not offenders, f"生产代码绕过只读工具表：{offenders}"


def test_mcp_adapter_does_not_mutate_registry() -> None:
    source = (JAGENT / "adapters/mcp.py").read_text(encoding="utf-8-sig")
    assert "registry.add(" not in source
    assert "def discover_mcp_tools(" in source
    assert "ToolBundle(spec, fn)" in source


def test_mcp_server_list_is_config_not_code() -> None:
    """MCP 服务清单只存在于 ``config/mcp.toml``（D-082）。

    服务名/端点/开关是 I6 数据。jagent/ 源码出现端点 env 变量、开关或旧 key
    别名 = 清单溜回代码（"加服务要改代码"的回归）。
    """
    banned = (
        "JAGENT_MCP_META_URL",
        "JAGENT_MCP_A_SHARE_URL",
        "JAGENT_MCP_ENABLED",
        "FUYAO_API_KEY",
        "THS_API_KEY",
        "AICUBES_API_KEY",
        "tonghuashun",
    )
    offenders = sorted(
        (path.relative_to(JAGENT).as_posix(), token)
        for path, text in _sources().items()
        for token in banned
        if token in text
    )
    assert not offenders, f"MCP 清单数据不得以代码/env 变量形式出现：{offenders}（服务清单在 config/mcp.toml）"


def test_human_never_takes_world_lock_before_the_commit_lock() -> None:
    """Human 的 check-then-emit 必须在 Writer 的唯一写入门禁内，否则 AB-BA 死锁。"""
    source = (JAGENT / "harness/human.py").read_text(encoding="utf-8-sig")
    assert "with self._writer.world.lock:" not in source
    assert "with self._writer.commit(), self._writer.world.lock:" in source


# --------------------------------------------------------------------------- #
# 3. 事件词表
# --------------------------------------------------------------------------- #


def test_every_spec_event_exists_in_contracts() -> None:
    implementation = {event.value for event in EventType}
    assert implementation >= SPEC_VOCAB, f"§3.2 的事件没实现：{SPEC_VOCAB - implementation}"


def test_required_fields_cover_every_event_type() -> None:
    """`validate_draft` 是唯一的必填字段闸门；少一个就等于该事件不设防。"""
    assert set(REQUIRED_FIELDS) == set(EventType)


def test_removed_delivery_machinery_is_gone() -> None:
    """D-061：旧交付栈（gate / Regime / Claim / Block / slot_render / grounding）
    连同 gate.checked 事件一起退役，禁止以兼容层复活。"""

    import jagent.contracts as contracts

    for name in ("Regime", "Claim", "Block", "GateVerdict", "GateMode", "Violation", "Fallback"):
        assert not hasattr(contracts, name), f"contracts.{name} 已退役，别再复活"
    assert "gate.checked" not in {event.value for event in EventType}
    for rel in ("gate", "grounding.py", "slot_render.py"):
        assert not (JAGENT / rel).exists(), f"jagent/{rel} 已退役，别再复活"


def test_d062_verify_has_no_expression_surface() -> None:
    """D-062：Verify 只有 postcondition/params/needs；expr 已彻底删除。"""
    from dataclasses import fields

    assert {item.name for item in fields(Verify)} == {"postcondition", "params", "needs"}


def test_d062_builtin_tool_contracts_are_data_with_provenance() -> None:
    """每个内置工具：观测都有来源声明；后置条件 id 都在 v1 库里且实现数据齐全。"""
    registry = build_default_registry(pathlib.Path("."))
    offenders: list[str] = []
    for spec in registry.specs():
        missing = set(spec.observations) - set(spec.observation_provenance)
        if missing:
            offenders.append(f"{spec.name}: observations without provenance {sorted(missing)}")
        for item in spec.postconditions:
            if item.id not in POSTCONDITION_PARAMS:
                offenders.append(f"{spec.name}: unknown postcondition {item.id!r}")
            if item.id == "read_back_matches" and spec.read_back is None:
                offenders.append(f"{spec.name}: read_back_matches without ReadBackSpec")
            if item.id == "schema_valid" and not isinstance(spec.observations_schema, dict):
                offenders.append(f"{spec.name}: schema_valid without observations_schema")
        for name in sorted(postcondition_observations(spec)):
            if not is_trusted_observation(spec, name):
                offenders.append(f"{spec.name}: postcondition reads untrusted observation {name!r}")
            if name == "exit_code" and spec.observation_provenance.get(name) is not Provenance.PROCESS:
                offenders.append(f"{spec.name}: process fact 'exit_code' must be declared PROCESS")
    assert not offenders, offenders


def test_contract_snapshot_covers_every_toolspec_field_except_description() -> None:
    """快照漏一个 ToolSpec 字段就等于多一个悄悄退化的后门（D-019 教训）。"""

    covered = set(_contract(_example_toolspec()))
    expected = {item.name for item in fields(ToolSpec)} - {"description"}
    assert covered == expected


def _example_toolspec() -> ToolSpec:
    return ToolSpec(name="probe", version="1", args_schema={})


def test_d062_step_verified_carries_the_verification_kind() -> None:
    assert "verification" in REQUIRED_FIELDS[EventType.STEP_VERIFIED]


def test_d062_executor_has_no_per_tool_verification_hooks() -> None:
    """读回只按 ReadBackKind 实现；executor 不得出现工具名分派表。"""
    text = (JAGENT / "harness" / "executor.py").read_text(encoding="utf-8")
    assert "_COMPLETION_CHECKS" not in text
    for tool in ("fs.write", "fs.delete", "shell.exec"):
        assert tool not in text, f"executor 里残留 per-tool 分支：{tool}"


def test_no_unwired_extension_ports_inside_harness() -> None:
    """G-23 re-baseline（2026-11-14）：ext/ 停车场已清空——judge 与
    contract_snapshot 迁入 harness 正编（judge 后又随 D-053 全局移除），
    resources.py（未接线的投机组件）删除，容器落地时从 git 复活。
    「图上没有的组件一个都不加」回归字面。"""
    assert not (JAGENT / "harness" / "ext").exists()


def test_every_event_type_has_an_emit_point() -> None:
    dead = sorted(event.value for event in EventType if not _emit_sites(event))
    assert dead == [], f"定义了但从未 emit 的事件：{dead}"


def test_planner_to_executor_has_no_admission_gate() -> None:
    """G-01 re-baseline（2026-11-14，D-001/D-026）：Session 无准入门。

    plancheck.py 的合法用途收敛为两处——Planner 的草稿自检（D-001）与
    runner 的修复复核（D-026）；Session 侧不得在 start_and_run 之前调它。
    """
    session = (JAGENT / "app" / "session.py").read_text(encoding="utf-8")
    assert "check_plan" not in session


def test_session_writes_events_only_through_the_writer() -> None:
    """G-02 re-baseline（§0.2 2026-11-02 修订 / D-033）：Session 承担 turn 编排
    并 emit 事件是规格明文接受的设计（TurnController 被 §8 删除后编排的落点）。

    仍然成立的两条边界：
    - Session 不直接写 EventStore——写一律经 Writer（本断言）；
    - Session 不做"对错"判定（判定在 Verifier）——设计约束，
      由判定组件的归属测试间接守住。
    """
    session = (JAGENT / "app" / "session.py").read_text(encoding="utf-8")
    assert "store.append" not in session, "Session 直接写 EventStore（绕过 Writer）"
    assert "EventStore(" not in session, "Session 自建 EventStore"
    assert "writer.emit" in session, "Session 的编排事实应经 Writer 落事件"


# --------------------------------------------------------------------------- #
# 环境治理（D-038）：门禁面 = 发布面。三组机械规则把 CI 事故（2026-11-15，
# ruff 查不存在的 scripts/ + 26 个 Windows 语义测试在 ubuntu 红）的教训
# 编码成仓库规则——困难=信号→识别缺失→反馈到仓库（Roadmap 02）。
# --------------------------------------------------------------------------- #

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

#: 本地私有（gitignored、公开树/CI 检出后不存在）的顶层路径，D-034 re-baseline。
LOCAL_ONLY_TOP_DIRS: frozenset[str] = frozenset({"docs", "scripts", "data"})

#: 对本地私有路径的**有意引用**登记处：`(文件名, 引用的顶层目录)`。
#: 新的未登记引用会让这里变红——登记动作本身就是"这个引用是刻意的"这一决定的痕迹。
LOCAL_ONLY_REFERENCE_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        (".pre-commit-config.yaml", "scripts"),  # 项目 AST 守卫：本地工具脚本（gitignored）
        ("AGENTS.md", "docs"),  # 语义权威指针：规格本地维护（D-034）
        ("architecture/v9/README.md", "docs"),  # V9 入口指向 Roadmap/V8 本地参考
        ("architecture/v9/ai-playbook.md", "docs"),  # AI 守则引用 V8 历史/ Roadmap 参考
        ("architecture/v9/s1.md", "docs"),  # S1 任务书引用 V9 宪法/Roadmap 本地文档
        ("architecture/v9/target-state.md", "docs"),  # 目标态引用 Roadmap/V8 本地参考
        ("AGENTS.md", "scripts"),  # 门禁与仓库地图：本地脚本（CI 不含）
        ("AGENTS.md", "data"),  # 仓库地图：运行时数据
        ("tests/README.md", "scripts"),  # 夹具说明提及（历史）
        ("jagent/config/eval/tasks.toml", "docs"),  # 语料头注释：规格溯源标注
        ("jagent/config/eval/tasks.toml", "scripts"),  # 语料头注释：runner 溯源标注
        ("jagent/config/protect.toml", ".env"),  # 高危清单引用的保护目标名（D-054）——清单里写明保护 .env 才是登记本身
        (
            "jagent/config/mcp.toml",
            ".env",
        ),  # 服务清单指引凭证位置（D-082）——key 走 .env 的 JAGENT_MCP_API_KEY，不进清单
        (
            "jagent/config/mcp.toml",
            "scripts",
        ),  # devtools 桥启动指引（D-083）——stdio 服务需 supergateway 桥接，桥命令是本地部署工具
        ("ui/README.md", "ui/dist"),  # 构建说明：产物目录
        ("README.md", ".env"),  # 运行时产物说明：用户自建（非仓库路径）
        ("README.md", "data"),  # 运行时产物说明：JAGENT_DATA_DIR 默认值（自动生成）
        ("CONTRIBUTING.md", "docs"),  # 本地私有内容说明（规格/台账）
        ("CONTRIBUTING.md", ".env"),  # 环境配置指引（用户自建）
        ("CONTRIBUTING.md", "data"),  # 并行协议：每会话独立数据根
        ("CONTRIBUTING.md", "scripts"),  # 本地私有工具指引（ci_check/hygiene，D-034）
        ("CONTRIBUTING.md", "ui/dist"),  # 前端构建说明
        ("deploy/README.md", ".env"),  # 部署配置指引（--env-file / EnvironmentFile）
        ("deploy/README.md", "ui/dist"),  # 面板构建产物挂载说明
    }
)

_REF_RE = re.compile(r"(?<![\w./-])((?:docs|scripts|data)/[\w\-./]+|\.env\b|ui/dist)")
_SCAN_SUFFIXES = (".md", ".yml", ".yaml", ".toml")


def _committed_files() -> list[str]:
    """公开树的文件清单（git ls-files）：本地私有文件天然不在扫描面。"""
    import subprocess

    completed = subprocess.run(["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    return [line for line in completed.stdout.splitlines() if line.endswith(_SCAN_SUFFIXES)]


def _committed_env_references() -> dict[str, set[str]]:
    """已提交的 md/yml/toml 中对本地私有路径的引用：`文件 -> {顶层目录}`。"""
    found: dict[str, set[str]] = {}
    for relative in _committed_files():
        path = REPO_ROOT / relative
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in _REF_RE.finditer(text):
            token = match.group(1)
            top = (
                ".env"
                if token.startswith(".env")
                else ("ui/dist" if token.startswith("ui/dist") else token.split("/", 1)[0])
            )
            if top in LOCAL_ONLY_TOP_DIRS or top in (".env", "ui/dist"):
                found.setdefault(relative, set()).add(top)
    return found


def test_document_references_to_local_only_paths_are_registered() -> None:
    """AGENTS.md/README 等已提交文档对本地私有路径的每处引用都必须登记。

    地图必须与领土一致（Roadmap 02 §4.1）：悬空指针会让新协作者/AI 会话
    在公开树上照着不存在的路径走。未登记的新引用 = 无意的悬空指针，拒绝合入。
    """
    found = _committed_env_references()
    unregistered = {
        (filename, top)
        for filename, tops in found.items()
        for top in tops
        if (filename, top) not in LOCAL_ONLY_REFERENCE_ALLOWLIST
    }
    assert not unregistered, (
        f"对本地私有路径的未登记引用：{sorted(unregistered)}"
        "——在 LOCAL_ONLY_REFERENCE_ALLOWLIST 登记理由，或改为引用公开树存在的路径"
    )


def test_workflow_paths_exist_in_the_published_tree() -> None:
    """CI/nightly 的 ruff/pytest 目标不得指向本地私有目录。

    事故本体（2026-11-15）：`ruff check jagent tests scripts` 在公开树上
    E902——门禁面必须等于发布面。
    """
    workflows = REPO_ROOT / ".github" / "workflows"
    assert workflows.is_dir(), "CI workflow 目录缺失"
    offenders: list[str] = []
    for path in sorted(workflows.glob("*.yml")):
        # 注释行是文档不是可执行门禁，剥掉后再扫
        lines = [line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()]
        for token in re.findall(r"[\w./\-]+", "\n".join(lines)):
            top = token.replace("\\", "/").split("/", 1)[0]
            if top in LOCAL_ONLY_TOP_DIRS:
                offenders.append(f"{path.name}: {token}")
    assert not offenders, f"workflow 引用了本地私有目录：{offenders}"


def test_ci_runs_the_full_offline_suite() -> None:
    """CI 的 pytest 必须跑全量离线套件（裸 `tests`，不允许 --ignore 测试目录）。

    事故的结构性放大器：CI 子集只覆盖 5/12 个测试目录，198 个测试零 CI 覆盖。
    全量化的另一个收益：新增测试目录自动进 CI，不需要有人记得改 workflow。
    （在线 e2e 由 addopts `-m "not llm"` 排除，与本规则无关。）
    """
    for name in ("ci.yml", "nightly.yml"):
        text = (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        commands = re.findall(r"pytest[^\n]*", text)
        assert commands, f"{name}: 没有 pytest 步骤"
        for command in commands:
            assert re.search(r"pytest(?:\s+-\S+)*\s+tests\b", command), (
                f"{name}: pytest 没有跑全量离线套件（裸 tests）：{command!r}"
            )
            assert "--ignore" not in command, f"{name}: pytest 用 --ignore 排除了测试目录：{command!r}"
