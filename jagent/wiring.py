"""JAgent v8 · 唯一装配处。

所有依赖在这里注入；其它模块不 new 具体实现。
测试与 demo 都从这里拿一个完全装好的 App。

多对话（D-034）：**每个对话一个会话栈**（Writer / Executor / Human / Runner /
Session / LLM 组件视图），共享底座（store / artifacts / registry）与
判定生成组件的**配置**。``App.stack_for(sid)`` 惰性装配；缺省 ``s_main``
向后兼容所有既有调用方。

LLM 组件按栈装配的原因：`model.called` 观测视图带**本栈 writer**——
跨会话共享组件会把所有栈的调用都打到缺省会话的账上。
"""

from __future__ import annotations

import uuid
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adapters.http_tools import HTTP_TOOL_NAMES, http_tool_bundles
from .adapters.knowledge_tools import KnowledgeReader, knowledge_read_bundle
from .adapters.mcp import McpServer, discover_mcp_tools
from .adapters.test_tool import TEST_TOOL_NAME, test_run_bundles
from .agent.planner import UnavailablePlanner
from .agent.router import AskRouter
from .app.runner import Runner, RunnerDeps
from .app.session import Session, SessionDeps, SessionIdentity
from .config import Config, load_config, runtime_env
from .contracts import Budget
from .environments import resolve_active
from .harness.artifacts import ArtifactStore
from .harness.executor import Executor
from .harness.fold import World, fold
from .harness.human import HumanCenter
from .harness.ownership import owner_session_id
from .harness.registry import ToolBundle, ToolRegistry, build_tool_registry, builtin_tool_bundles
from .harness.repair import HeuristicRepairer
from .harness.report import Reporter
from .harness.store import EventStore
from .harness.verify import Verifier
from .harness.writer import Writer
from .ports import ModelPort, PlannerPort, ProposePort, RepairerPort, RouterPort

SESSION_ID = "s_main"


@dataclass
class SharedComponents:
    """跨会话共享的底座：存储 / 工具 / 合规门 / 配置——无 per-会话状态。

    LLM 组件（router / planner / propose / repairer）**不**在这里：它们持有
    观测视图（带本栈 writer），按栈装配——否则 `model.called` 全部打到
    缺省会话的账上（D-034 review 修正）。
    """

    store: EventStore
    artifacts: ArtifactStore
    registry: ToolRegistry
    workspace: Path
    root: Path
    verifier: Verifier
    reporter: Reporter
    model: ModelPort | None
    config: Config
    budget: Budget
    env: dict[str, str]
    #: 显式注入的 router/planner/propose（测试/特殊装配）：全部栈共享，
    # 优先于按栈的 LLM 装配；None = 有模型用 LLM、无模型用诚实降级。
    router_param: RouterPort | None = None
    planner_param: PlannerPort | None = None
    propose_param: ProposePort | None = None
    #: 显式注入的 repairer（测试/特殊装配）：全部栈共享它，不再按栈观测。
    repairer_override: RepairerPort | None = None
    #: 显式注入的收尾总结器（D-042）：None = 有模型就按栈装配、没模型就没有总结。
    summarizer: Any = None


@dataclass
class SessionStack:
    """一个对话的执行组件集（事件按这里的 session_id 打戳）。"""

    session_id: str
    writer: Writer
    executor: Executor
    human: HumanCenter
    runner: Runner
    session: Session

    def rebind(self, world: World) -> None:
        """reload 后重绑投影：writer.world 是 Session/Runner/Executor 的世界入口。"""
        self.writer.world = world

    def rebind_registry(self, registry: ToolRegistry) -> None:
        """环境绑定变更后重绑工具表：合同快照按 ToolSpec 静态字段比对，spec 不变
        → 在途 run 的契约复核仍通过；绑定（闭包捕获的 resolved env）即新目标。"""
        self.executor.registry = registry
        self.runner.registry = registry


@dataclass
class App:
    store: EventStore
    world: World
    shared: SharedComponents
    registry: Any
    verifier: Verifier
    reporter: Reporter
    root: Path
    stacks: dict[str, SessionStack] = field(default_factory=dict)
    #: 内容寻址产物库（缺口 5：advice/report 全文落盘后按 artifact_id 取回）。
    artifacts: Any = None
    #: 本次装配注册进来的 MCP 工具名（空 = 没接 MCP）。只用于观察，不参与判定。
    mcp_tools: tuple[str, ...] = ()
    #: 外部（MCP）工具 bundles：环境绑定变更重建注册表时原样带上（D-079 装配边界）。
    mcp_bundles: tuple[ToolBundle, ...] = ()
    #: http 工具的传输注入点（测试用 MockTransport；生产 = None 走真实网络）。
    http_transport: Any = None

    # ------------------------------------------------------------ 会话管理 --
    def stack_for(self, session_id: str | None = None) -> SessionStack:
        """取（或惰性装配）一个会话栈；缺省 ``s_main``（向后兼容）。"""
        sid = session_id or SESSION_ID
        if sid not in self.stacks:
            self.stacks[sid] = self._build_stack(sid)
        return self.stacks[sid]

    def session_for(self, session_id: str | None = None) -> Session:
        """取（或惰性装配）一个对话的 Session；缺省 ``s_main``。"""
        return self.stack_for(session_id).session

    def session_for_run(self, run_id: str) -> Session:
        """按 run 归属路由入口（decide/cancel/查询），不误用默认会话的 Runner（RVW-15）。

        所有权只从事件事实解析，与 ``Session._writer_for_run`` 共用唯一解析器。
        找不到 RUN_STARTED 时回落到默认会话——调用方通常已对未知 run 做过 404。
        """

        owner = owner_session_id(self.store.read(run_id=run_id), run_id)
        return self.session_for(owner)

    def create_session(self) -> str:
        """新建一个对话，返回 session_id。首条消息落事件前不出现在列表里
        （fold 惰性建态）——创建即注册组件栈，不落任何事件。"""
        session_id = "s_" + uuid.uuid4().hex[:8]
        self.stack_for(session_id)
        return session_id

    def _build_stack(self, session_id: str) -> SessionStack:  # noqa: C901 - 预存复杂度热点（架构审计 §3 P1-1 God Object），待专项重构；门禁仍拦截新增热点
        shared = self.shared
        writer = Writer(shared.store, self.world, session_id)
        executor = Executor(shared.registry, shared.artifacts, writer, workspace=shared.workspace, budget=shared.budget)
        human = HumanCenter(writer)

        # 可观测性视图按栈发：model.called 落对会话（D-031/D-034）。
        def observed(purpose: str) -> Any:
            from .harness.observability import ObservationModel

            return ObservationModel(shared.model, purpose=purpose, writer=writer, artifacts=shared.artifacts)

        # LLM 组件按栈装配（无跨会话状态）；显式注入的实例优先（测试/特殊装配）。
        repairer = shared.repairer_override
        router = shared.router_param
        planner = shared.planner_param
        propose = shared.propose_param
        if shared.model is not None:
            if repairer is None:
                from .agent.llm_repair import LLMRepairer

                repairer = LLMRepairer(observed("repair"), config=shared.config)
            if router is None:
                try:
                    from .agent.llm_router import LLMRouter

                    router = LLMRouter(observed("router"), config=shared.config)
                except ImportError:
                    router = AskRouter()
            if planner is None:
                try:
                    from .agent.llm_planner import LLMPlanner

                    planner = LLMPlanner(
                        observed("planner"),
                        shared.registry,
                        config=shared.config,
                        max_steps=shared.config.budget.max_steps,
                        skills_root=shared.root / "skills",
                        standards_root=shared.root / "standards",
                    )
                except ImportError as exc:
                    warnings.warn(
                        f"llm_planner 导入失败，降级为 UnavailablePlanner: {exc}",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                    planner = UnavailablePlanner()
            if propose is None:
                try:
                    from .agent.propose import Propose

                    propose = Propose(observed("propose"), config=shared.config)
                except ImportError:  # pragma: no cover - 同包模块，正常不会缺
                    propose = None
        if router is None:
            router = AskRouter()
        if planner is None:
            planner = UnavailablePlanner()
        if repairer is None:
            repairer = HeuristicRepairer()

        # 收尾复述（D-042 / I8）：模型不进 run 的终态事务——Runner 不持有总结器，
        # 由 Session 在终态之后调用；观测视图仍带本栈 writer（purpose=reporter）。
        summarizer = shared.summarizer
        if summarizer is None and shared.model is not None:
            from .agent.summarize import LLMSummarizer

            summarizer = LLMSummarizer(observed("reporter"), config=shared.config)

        runner = Runner(
            deps=RunnerDeps(
                writer=writer,
                executor=executor,
                verifier=shared.verifier,
                repairer=repairer,
                reporter=shared.reporter,
                human=human,
                budget=shared.budget,
                registry=shared.registry,
                auto_approve=frozenset(shared.budget.auto_approve_tools),
                env=shared.env,
                artifacts=shared.artifacts,
                skills_root=shared.root / "skills",
            )
        )
        session = Session(
            deps=SessionDeps(
                writer=writer,
                router=router,
                planner=planner,
                propose=propose,
                runner=runner,
                human=human,
                budget=shared.budget,
                registry=shared.registry,
                artifacts=shared.artifacts,
                summarizer=summarizer,
                owner_resolver=self.session_for_run,
            ),
            identity=SessionIdentity(
                workspace=shared.workspace,
                session_id=session_id,
                root=shared.root,
            ),
            fallback_router=AskRouter(),
        )
        return SessionStack(
            session_id=session_id,
            writer=writer,
            executor=executor,
            human=human,
            runner=runner,
            session=session,
        )

    # ---------------------------------------------------------- 兼容属性 --
    @property
    def writer(self) -> Writer:
        return self.stack_for().writer

    @property
    def executor(self) -> Executor:
        return self.stack_for().executor

    @property
    def human(self) -> HumanCenter:
        return self.stack_for().human

    @property
    def runner(self) -> Runner:
        return self.stack_for().runner

    @property
    def session(self) -> Session:
        return self.stack_for().session

    @property
    def repairer(self) -> Any:
        return self.stack_for().runner.repairer

    # -------------------------------------------------------------- 生命周期 --
    def refresh_environment(self) -> None:
        """环境绑定/档案变更后重建工具表：装配期重解析，所有会话栈重绑。

        无热切换语义（I7）：变更由显式管理动作（激活/修改环境 API）触发，
        下一次工具调用即用新绑定；重建只换绑定闭包，ToolSpec 合同字段不变，
        在途 run 的契约快照复核不受影响。
        """
        registry = build_tool_registry(
            self.shared.workspace,
            protect=self.shared.config.protect,
            external_bundles=self.mcp_bundles,
            extra_bundles=[
                *http_tool_bundles(
                    resolve_active(self.root),
                    self.shared.budget,
                    self.shared.config.redact,
                    transport=self.http_transport,
                ),
                knowledge_read_bundle(
                    KnowledgeReader(
                        root=self.root,
                        redact_rules=self.shared.config.redact,
                        load_events=self.shared.store.read,
                    )
                ),
            ],
        )
        self.shared.registry = registry
        self.registry = registry
        for stack in self.stacks.values():
            stack.rebind_registry(registry)

    def reload(self) -> World:
        """从事件日志重建世界（重放）。零模型调用；所有会话栈重绑投影。"""
        with self.stack_for().writer.commit(), self.world.lock:
            self.world = fold(self.store.read())
            for stack in self.stacks.values():
                stack.rebind(self.world)
        return self.world

    def close(self) -> None:
        self.store.close()


@dataclass(frozen=True)
class BuildOptions:
    """装配选项（整洁度 Finding 5）。

    原来是 ``build_app`` 的 11 个关键字参数；这里只把它们收进一个 frozen
    dataclass，装配逻辑与运行时对象图保持不变。
    """

    budget: Budget | None = None
    repairer: RepairerPort | None = None
    router: RouterPort | None = None
    planner: PlannerPort | None = None
    model: ModelPort | None = None
    propose: ProposePort | None = None
    mcp_servers: Sequence[McpServer] | None = None
    config: Config | None = None
    summarizer: Any = None
    #: http 工具传输注入点（测试/FakeTransport；生产 = None）：装配期依赖注入。
    http_transport: Any = None
    #: 是否装配 test.run（复合测试工具）。默认关：工具目录跨过短名单阈值会改变
    #: 规划期的模型调用次数（tool_selector 的 8 个阈值），所以能力按装配开启。
    include_test_tool: bool = False


def build_app(root: str | Path, *, options: BuildOptions | None = None) -> App:
    """装配根。

    `model` 为空 => 诚实降级装配：不猜意图（AskRouter），不拆计划（UnavailablePlanner）。
    `model` 非空 => Router / Planner 换成 LLM 实现（模型起草、代码校验），Harness 一行不改。
    `mcp_servers` 非空 => 把 MCP 服务暴露的工具注册进 ToolRegistry（工具层），
    planner 通过 descriptors 看见它们，executor 通过 registry.call 调用它们。
    `summarizer` 是收尾总结器（D-042）：不传时「有模型就按栈装配一个」，
    传 None 且无模型 = 没有总结能力（模板摘要）；显式传入时用注入的实例（测试/特殊装配）。

    配置（prompt / budget）在**这里**读一次并注入各组件（宪法 I6）：
    显式传 ``config`` 时用它（测试/替换配置树），否则读包内 ``jagent/config/``。
    缺文件或缺字段直接抛错，没有"用代码里的默认值继续跑"的分支。

    多对话（D-034）：判定与生成的**配置**跨会话共享；LLM 组件按栈装配
    （观测视图带本栈 writer）；每会话组件栈由 ``App.stack_for(sid)`` 惰性装配，
    缺省 ``s_main``。
    """
    options = options if options is not None else BuildOptions()
    # 拆回局部变量：下面的装配逻辑一行不改，行为与分组前完全一致。
    config = options.config
    budget = options.budget
    repairer = options.repairer
    router = options.router
    planner = options.planner
    model = options.model
    propose = options.propose
    mcp_servers = options.mcp_servers
    summarizer = options.summarizer

    root = Path(root)
    config = config if config is not None else load_config()
    workspace = root / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    store = EventStore(root / "events.db")
    world = fold(store.read())
    artifacts = ArtifactStore(root / "artifacts")
    budget = budget or config.budget
    mcp_bundles = discover_mcp_tools(mcp_servers) if mcp_servers else []
    http_bundles = http_tool_bundles(resolve_active(root), budget, config.redact, transport=options.http_transport)
    knowledge_bundle = knowledge_read_bundle(
        KnowledgeReader(root=root, redact_rules=config.redact, load_events=store.read)
    )
    # 测试是"一个工具"，不是第二条执行环：agent 调一次，内部确定性执行 + 判定。
    # 按装配开启（默认关），避免默认工具目录变化改变规划行为。
    test_bundles = test_run_bundles(root, transport=options.http_transport) if options.include_test_tool else []
    registry = build_tool_registry(
        workspace,
        protect=config.protect,
        external_bundles=mcp_bundles,
        extra_bundles=[*http_bundles, knowledge_bundle, *test_bundles],
    )
    # 内置族（fs/shell + http + knowledge + test）优先；MCP 是工具层的外部提供方，重名跳过。
    builtin_names = {bundle.spec.name for bundle in builtin_tool_bundles(workspace, config.protect)} | set(
        HTTP_TOOL_NAMES
    )
    if options.include_test_tool:
        builtin_names.add(TEST_TOOL_NAME)
    mcp_tools: tuple[str, ...] = tuple(name for name in registry.names() if name not in builtin_names)
    verifier = Verifier()
    reporter = Reporter()
    #: 本次启动的代码/配置指纹：算一次，注入 Runner；每个 run 直接抄进 run.started。
    #: 重放只读事件里的这份 fingerprint，不再碰配置文件。
    env = runtime_env(config)

    # `NoModel` 是「没接模型」的哨兵：传进来等同于没传，不能因此装上 LLM 组件。
    from .ports import NoModel

    if isinstance(model, NoModel):
        model = None

    # 可观测性（D-031）：S3 Langfuse 导出后端待实现——账号已配
    # （.env LANGFUSE_*，当前 LANGFUSE_ENABLED=false）；实现时按 OTel GenAI
    # 语义规范命名（gen_ai.request.model / gen_ai.usage.*），把 turn/run/model
    # 三级 Span 导出到 Langfuse（支持 OTLP）。S4 可观测性注入
    # （observability.get_trace 只读工具，路线图 14 §5）同样后置。

    # 修复器：没接模型仍用启发式（只翻倍 timeout）；接了模型才让模型提计划。
    # 显式注入的 repairer 优先（测试 / 特殊装配），按栈装配时不被覆盖。
    repairer_override = repairer

    # 接模型：Router / Planner 换成 LLM 实现；不接模型则用诚实降级
    # （不猜意图、不拆计划），而不是回到模板场景层。

    shared = SharedComponents(
        store=store,
        artifacts=artifacts,
        registry=registry,
        workspace=workspace,
        root=root,
        verifier=verifier,
        reporter=reporter,
        model=model,
        router_param=router,
        planner_param=planner,
        propose_param=propose,
        config=config,
        budget=budget,
        env=env,
        repairer_override=repairer_override,
        summarizer=summarizer,
    )
    app = App(
        store=store,
        world=world,
        shared=shared,
        registry=registry,
        verifier=verifier,
        reporter=reporter,
        root=root,
        artifacts=artifacts,
        mcp_tools=mcp_tools,
        mcp_bundles=tuple(mcp_bundles),
        http_transport=options.http_transport,
    )
    app.stack_for(SESSION_ID)  # 缺省会话装配（s_main，向后兼容）
    return app
