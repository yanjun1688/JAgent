# 第 14 篇：Agent 可观测性 —— Tracing、Metrics 与全链路监控

系列定位：面向有 3+ 年经验的后端开发者，从零构建 Agent Harness 工程能力体系

上一篇回顾：[第 13 篇]我们拆解了验证循环——Plan-Build-Verify-Fix 闭环、三种验证方法、Guides vs Sensors 框架，解决了"Agent 说完成了但没做对"的问题

本篇核心问题：Agent 执行了 50 步操作，出问题时如何快速定位哪一步出了问题？

## 一、场景切入：从 Top 30 到 Top 5，靠的不是换模型

2026 年 2 月，LangChain 团队做了一件让社区震动的事：他们的编程 Agent deepagents-cli 在 Terminal Bench 2.0 基准测试中，得分从 52.8% 跃升至 66.5%——排名从 Top 30 以外冲进 Top 5。整个过程中，模型没换（固定使用 gpt-5.2-codex），他们只改了一样东西：Harness。

关键问题来了：他们怎么知道该改什么？

答案就藏在可观测性里。LangChain 团队在每轮实验中都用 LangSmith 记录完整的 Tracing 数据——每次 LLM 调用的输入输出、每次工具调用的参数和结果、每一步的耗时和 token 消耗。然后他们构建了一个 Trace Analyzer Skill：从 LangSmith 拉取上一轮运行的追踪数据，并行启动多个错误分析 Agent 各自诊断失败原因，主 Agent 综合所有发现，提出 Harness 改进建议。

LangChain 将这一方法类比为机器学习中的 Boosting——每轮聚焦上一轮的错误，迭代改进。没有 Tracing 数据，这一切都不可能发生。模型是黑盒，但 Tracing 把黑盒的输入输出变成了可分析的数据。

LangChain 在概念指南中直言："你不运行 Agent，就不知道它会做什么。" 传统软件的真相在代码里，Agent 的真相在运行轨迹里。当 Agent 执行了 200 步、耗时两分钟完成一个任务，而在第 23 步走错了方向——没有 Tracing，你根本无从知晓。

问题很清楚了：Agent 系统的可观测性不是"锦上添花"，而是"没有就活不下去"的基础设施。本文将拆解可观测性三支柱在 Agent 场景的适配、LangChain 的三层观测原语、Trace Analyzer Skill、可观测性注入（给 AI 看的观测数据），以及 OpenTelemetry 在 Agent 场景的落地实践。

## 二、Agent 可观测性 ≠ 传统软件可观测性

### 2.1 本质差异：从"调试代码"到"调试推理"

传统软件出问题时，你检查错误日志、看堆栈追踪、找到失败的代码行。Agent 出问题时，没有堆栈——因为没有代码失败，失败的是推理。

LangChain 在概念指南中精辟地总结了这一转变：

"当 Agent 耗时两分钟、执行 200 步完成一个任务，在中间某处犯了错误时，这是一种不同类型的错误。没有堆栈追踪——因为没有代码失败。失败的是 Agent 的推理。"

传统可观测性回答的问题是："哪个服务挂了？响应多慢？错误率多少？" Agent 可观测性需要回答的问题完全不同：

| 传统软件问题     | Agent 问题                                               |
|------------------|----------------------------------------------------------|
| 服务是否存活？   | Agent 是否真的做了它声称做的事？                         |
| 响应延迟多少？   | 为什么这次任务成本比平时高 10 倍？                       |
| 错误率多少？     | 为什么 Agent 在第 23 步选了 edit_file 而不是 read_file？ |
| CPU/内存使用率？ | Agent 是在学习，还是在重复犯同样的错误？                 |

### 2.2 三支柱的 Agent 适配

可观测性三支柱（Tracing、Metrics、Logging）在后端工程师眼中是老朋友了。但在 Agent 场景，每一层都需要重新定义。

### 2.3 Tracing：从服务调用链到推理链路

传统 Tracing：记录 HTTP 请求的完整调用链（API Gateway → Service A → Service B → DB），每个 Span 是一次服务调用。

Agent Tracing：记录每一次 Think → Act → Observe 的完整链路。每个 Span 不仅记录"调了什么"，还要记录"推理了什么"——完整的 prompt、模型返回的结果、工具调用的参数和返回值、每一步的 token 消耗和耗时。

LangChain 定义了三个观测原语，层层递进：

*（原文此处为示意图，复制时未保留）*

- Run：单次执行步骤（一次 LLM 调用及其输入输出）。这是最细粒度的观测单位，用于调试"Agent 在这一步想了什么、做了什么"
- Trace：完整的 Agent 执行链路，链接所有 Run，展示嵌套结构（子 Agent 调用是父 Run 的子节点）
- Thread：多轮对话的上下文聚合，将多个 Trace 串联成一个会话——用于发现"第 6 轮的错误假设如何在第 11 轮爆发"

LangChain 特别强调：Agent Tracing 的数据量远超传统分布式追踪。传统分布式追踪通常几百字节，而 Agent Tracing 可以达到数百 MB——因为每一步的完整 prompt 和模型输出都需要记录。

后端类比：Agent Tracing ≈ 分布式链路追踪（Jaeger/Zipkin/SkyWalking）。传统 Span 记录"服务 A 调了服务 B，耗时 50ms"，Agent Span 记录"Agent 在第 23 步调了 edit_file 工具，传入参数 X，返回结果 Y，消耗 1200 token"。两者的共同原则：把分散的执行步骤串联成可追溯的链路。两个维度都真正相似——"为什么需要它"（多步执行的因果链需要被还原）和"它如何工作"（通过 parent-child Span 嵌套形成树形结构）。

### 2.4 Metrics：从技术指标到业务指标

传统 Metrics：QPS、延迟 P99、错误率、CPU/内存使用率。

Agent Metrics：除了技术指标，更需要业务指标：

| 指标类别 | 具体指标                       | 为什么重要             |
|----------|--------------------------------|------------------------|
| 成本     | 单任务总 token、token 消耗速率 | Agent 循环会几何级烧钱 |
| 效率     | 轮次数、工具调用频率           | 过多轮次暗示效率问题   |
| 质量     | 任务完成率、人工介入率         | 衡量 Agent 实际有效性  |
| 异常     | 连续相同工具调用、成本异常飙升 | 循环检测和预算保护     |

CNCF 在 2026 年 8 月的博客中强调了一个关键实践：成本是金丝雀。突然的成本飙升几乎总是意味着 bug——循环、模型路由错误、或上下文无限膨胀。应该先对成本告警，再去调试原因。

同时，CNCF 也给出了一个重要的基数警告：永远不要把 session_id 放入 Prometheus 标签。生产系统每天运行数千个 Agent 会话，如果把唯一标识符作为指标标签，会导致基数爆炸，压垮 Metrics 服务器。单会话详情留给 Tracing 后端或结构化日志。

后端类比：Agent Metrics ≈ Prometheus + Grafana（Agent 专属 Dashboard）。就像后端用 Prometheus 监控 QPS 和延迟，Agent 系统用同样的工具监控 token 消耗和任务完成率。关键区别：传统指标关注"系统健康"，Agent 指标还要关注"推理健康"。

### 2.5 Logging：从全文检索到会话聚合

传统 Logging：结构化日志（JSON 格式），支持全文检索（ELK Stack）。

Agent Logging：结构化日志 + 会话级日志聚合。同一个 session_id 的所有日志聚合查看，支持回放和调试。

关键新特性：日志要对 Agent 可读。不只是给人看，还要能被 Agent 用来自我调试。这一点将在第五节"可观测性注入"中展开。

后端类比：Agent Logging ≈ ELK Stack（Elasticsearch + Logstash + Kibana）。session_id ≈ 分布式追踪中的 trace_id，用它把分散的日志聚合到一起。区别在于：Agent 日志中不仅记录"发生了什么"，还记录"Agent 想了什么"——prompt 和推理过程都需要被记录。

## 三、Trace Analyzer Skill：可观测性驱动的改进闭环

### 3.1 工作流程

LangChain 的 Trace Analyzer Skill 是目前 Agent 可观测性领域最具创新性的实践。它把"分析追踪数据→发现失败模式→改进 Harness"这个过程自动化为一个可复用的 Agent Skill。

工作流程的三个步骤：

- 获取追踪数据：从 LangSmith 拉取上一轮运行的完整追踪数据，包括每次 LLM 调用的输入输出、工具调用记录、耗时和 token 消耗
- 并行错误分析与综合发现：并行启动多个错误分析 Agent，每个 Agent 独立分析一批失败案例的诊断原因；然后主 Agent 汇总所有发现，提出针对性的 Harness 改进建议。LangChain 明确指出这一步"类似机器学习中的 Boosting——每轮聚焦上一轮的错误"
- 针对性修改：对 Harness 做修改后进入下一轮评估。LangChain 提醒：人类在这一步中可以帮助验证和讨论建议，但不是必需的；主要风险是过拟合到特定任务，损害泛化能力

### 3.2 为什么有效：Boosting 思想

传统机器学习中的 Boosting（如 AdaBoost、Gradient Boosting）的核心思想是：每轮训练聚焦上一轮分错的样本。LangChain 把这个思想搬到了 Harness 工程中：

- 传统 Boosting：每轮训练聚焦上一轮预测错误的样本
- Trace Analyzer：每轮改进聚焦上一轮执行失败的任务

这个类比的本质相似性在于：两者都是错误驱动的迭代改进。不是随机尝试改动，而是用数据告诉你"哪里最需要改"。

### 3.3 实际效果

LangChain 通过 Trace Analyzer 发现的失败模式包括：推理错误、不遵循任务指令、缺少测试和验证、超时等。针对性的改进包括：在系统提示词中强制 Plan-Build-Verify-Fix 闭环、添加 PreCompletionChecklistMiddleware、引入 LoopDetectionMiddleware 检测死循环、采用推理三明治策略优化推理预算分配——这些改进正是第 13 篇拆解的内容。

没有 Tracing 数据，这些改进都是"凭感觉"；有了 Tracing 数据，每一次改动都有数据支撑。

后端类比：Trace Analyzer Skill ≈ APM（应用性能管理）的自动根因分析。就像 Datadog 或 Dynatrace 用算法自动分析调用链中的性能瓶颈，Trace Analyzer 用 LLM 自动分析 Agent 轨迹中的推理错误。两个维度都真正相似——"为什么需要它"（人工分析大量执行轨迹不现实）和"它如何工作"（用自动化工具从执行数据中提取失败模式）。区别在于：传统 APM 分析的是"哪一步慢"，Trace Analyzer 分析的是"哪一步推理错了"。

## 四、OpenTelemetry 在 Agent 场景的落地

### 4.1 GenAI 语义规范

OpenTelemetry 的 GenAI 语义规范（GenAI Semantic Conventions）在 2026 年迁移到独立仓库，标志着 Agent 可观测性正式成为一等公民。这套规范定义了标准化的属性名称、Span 类型和指标，使得不同框架的追踪数据可以互通。

核心属性包括：

| 属性                       | 说明          | 示例               |
|----------------------------|---------------|--------------------|
| gen_ai.request.model       | 模型名称      | gpt-5.2-codex      |
| gen_ai.usage.input_tokens  | 输入 token 数 | 1500               |
| gen_ai.usage.output_tokens | 输出 token 数 | 800                |
| gen_ai.operation.name      | 操作类型      | chat, execute_tool |
| gen_ai.workflow.name       | 工作流名称    | multi_agent_rag    |

Metacto 在 2026 年的技术分析中指出：OpenTelemetry 的 GenAI 语义规范是 2026 年正在收敛的标准——它定义了厂商中立的 schema，包括模型名称、输入输出 token 数、工具调用及结果，使得同一份追踪数据可以在 Datadog、Honeycomb、Langfuse、Arize Phoenix 等不同后端之间移植。

### 4.2 Span 设计：Agent Loop 映射

Span 层级映射规则：

- Trace = 一个完整的 Agent 任务执行（从接收用户请求到返回最终结果）
- Span = 一次 Agent Loop 迭代（一轮 Think-Act-Observe）
- 子 Span = 一次 LLM 调用或一次工具调用

每个 Span 携带自定义属性：tool_name、token_count（输入/输出）、model_version、session_id、user_id。

### 4.3 OpenAI Agents SDK 的内置追踪

OpenAI Agents SDK 已经内置了完整的追踪能力——无需手写埋点代码。每次 Runner.run() 自动包装为一个 Trace，内部每种操作自动成为嵌套 Span：

| SDK Span 类型   | 对应操作                                        |
|-----------------|-------------------------------------------------|
| agent_span      | 一个 Agent 的完整执行                           |
| generation_span | 一次 LLM 生成（含输入输出、模型名、token 用量） |
| function_span   | 一次函数工具调用（含参数和结果）                |
| handoff_span    | Agent 间的控制转移                              |
| guardrail_span  | 护栏评估（含 tripwire 是否触发）                |

默认情况下，这些 Span 导出到 OpenAI 自己的 Traces Dashboard。通过添加 OTLP 处理器，可以同时导出到任意 OpenTelemetry 兼容的后端（如 Jaeger、OpenObserve、Arize Phoenix）。关键是：Agent 的追踪数据和基础设施的追踪数据在同一个后端，不再需要手动对齐时间戳。

### 4.4 可观测性工具生态

2026 年的 Agent 可观测性工具生态已经形成多个层次：

| 工具          | 定位               | 特点                                       |
|---------------|--------------------|--------------------------------------------|
| LangSmith     | LangChain 官方平台 | 与 LangGraph 深度集成，支持 Trace + Eval   |
| Arize Phoenix | 开源可观测性       | 拥有 OpenInference 标准，10K+ GitHub Stars |
| Langfuse      | 开源可观测性       | 支持自托管，多框架兼容                     |
| OpenTelemetry | 标准协议           | 框架无关，OTLP 导出，可对接任意后端        |

Arize Phoenix 在 2026 年 6 月达到 10,000 GitHub Stars，月安装量超过 240 万。它拥有 OpenInference 标准——一套为 OpenTelemetry 提供框架原生追踪的自定义 instrumentation SDK，覆盖 37+ 框架集成（26+ Python 框架 + 11+ TypeScript 框架）。

后端类比：Agent 可观测性工具生态 ≈ 传统 APM 工具生态。LangSmith ≈ 专用 APM（如针对特定框架的监控），Arize Phoenix ≈ 开源 APM（如 Prometheus + Grafana），OpenTelemetry ≈ 通用标准协议（如 OpenTracing/OpenCensus 合并后的标准）。后端工程师已经熟悉这套分层：标准协议层 + 开源实现层 + 商业平台层。

## 五、可观测性注入：给 AI 看的观测数据

### 5.1 范式转变：从"给人看"到"给 AI 看"

这是 Agent 可观测性中最反直觉、也最重要的观点。

- 传统观念：观测数据是给人看的。工程师通过 Dashboard 排查问题，看 Grafana 面板找异常，查 ELK 日志定位错误。
- 新观念：Agent 也需要"看"观测数据来自我调试。

当 Agent 执行任务时遇到问题——工具调用失败、服务响应异常、上游依赖不可用——它不应该只是"重试三次然后放弃"。如果给它工具去查询日志、看指标、读链路追踪，它就能像运维工程师一样"看监控"来定位问题。

### 5.2 实现方式：把观测能力变成工具

实现"可观测性注入"的方法是把观测系统的查询能力封装为 Agent 可调用的工具：

| 工具名                   | 功能                                   | 类比运维操作                  |
|--------------------------|----------------------------------------|-------------------------------|
| search_logs              | 查询结构化日志，按关键词/时间范围过滤  | kubectl logs 或 Kibana 搜索   |
| get_metrics              | 查询时间序列指标，如 CPU、延迟、错误率 | PromQL 查询或 Grafana 面板    |
| get_trace                | 获取指定请求的完整链路追踪             | Jaeger/Zipkin 查看 Trace 详情 |
| get_error_groups         | 获取错误聚合分组                       | Sentry 错误面板               |
| get_log_volume_anomalies | 检测日志量异常飙升                     | 异常检测告警                  |

有了这些工具，Agent 的行为模式从"盲目重试"变成"诊断后行动"：

```text
Agent: 调用 deploy_service 工具 → 失败
Agent: 调用 search_logs("deploy_service error") → 发现数据库连接超时
Agent: 调用 get_metrics("db_connection_time") → 确认 P99 延迟从 50ms 飙升到 5000ms
Agent: 分析根因 → 数据库连接池耗尽
Agent: 调整连接池配置后重试 → 成功
```

这个模式在 2025-2026 年的 AI DevOps 实践中越来越普遍。开源项目 TheNightOps 已经实现了将 search_logs、get_metrics、get_traces、get_error_groups、get_log_volume_anomalies 等工具暴露给 Agent，让 Agent 自主调查 Kubernetes 集群和云基础设施中的 incident。

### 5.3 为什么这很重要

CNCF 在 2026 年 8 月的博客中指出一个关键实践：自动化会话审查。当 Agent 每天运行数百个会话时，人工审查每一个不现实。解决方案是：对完成的 Trace 运行自动化分析（时长、成本、工具数、循环检测、token 效率标记），异常会话被标记供人工审查。

但这只是"给人看的观测"的自动化。真正的范式跃迁是：让 Agent 自己看自己的观测数据。当 Agent 在执行过程中遇到障碍，它不需要停下来等人介入——它可以自己查日志、看指标、读 Trace，然后做出决策。

后端类比：可观测性注入 ≈ 让应用程序能查自己的监控（自监控）。传统后端中，应用不会主动查自己的 Prometheus 指标——这完全是运维工程师的职责。但在 Agent 系统中，Agent 同时是"执行者"和"运维工程师"，它需要能查自己的监控来自我修复。两个维度都真正相似——"为什么需要它"（执行者在遇到问题时需要诊断能力）和"它如何工作"（通过把观测 API 封装为工具，让 Agent 调用）。传统系统无直接对应——这是 Agent 独有的新模式。

## 六、后端视角映射

| Agent 可观测性概念                 | 后端对应概念                               | 共同原则                       |
|------------------------------------|--------------------------------------------|--------------------------------|
| Agent Tracing（Run/Trace/Thread）  | 分布式链路追踪（Jaeger/Zipkin/SkyWalking） | 把分散步骤串联成可追溯链路     |
| Agent Metrics（token/轮次/完成率） | Prometheus + Grafana                       | 量化系统行为，告警异常         |
| Agent Logging（会话级聚合）        | ELK Stack（trace_id 聚合）                 | 结构化日志按 ID 聚合查看       |
| Trace Analyzer Skill               | APM 自动根因分析                           | 自动化从执行数据中提取失败模式 |
| 可观测性注入（给 AI 看的观测）     | 无直接对应（Agent 独有模式）               | 让执行者拥有诊断能力           |
| OpenTelemetry GenAI 规范           | OpenTelemetry 语义规范                     | 标准化属性实现跨框架互通       |
| 成本监控（token 金丝雀）           | 成本监控（云账单告警）                     | 成本异常是 bug 的早期信号      |
| 自动会话审查                       | APM 异常检测 + 告警                        | 自动标记异常供人工审查         |

核心洞察：后端工程师在分布式追踪、Prometheus 监控、ELK 日志分析上的经验可以直接迁移到 Agent 可观测性。唯一的新挑战是两个：第一，Agent Tracing 的数据量远超传统追踪（需要记录完整 prompt 和推理过程）；第二，"可观测性注入"是 Agent 独有的新模式——传统应用不会自己查自己的监控，但 Agent 需要。

## 七、代码实战：用 OpenTelemetry 为 Agent Loop 添加 Tracing

下面实现一个带完整 Tracing 的 Agent Loop，展示 Span 层级设计、自定义属性、以及 Trace 的控制台导出：

```python
"""
Agent Loop 可观测性实战
用 OpenTelemetry 为 Agent 的 Think-Act-Observe 循环添加 Tracing
Span 层级：Trace（任务）→ Span（Loop 迭代）→ 子 Span（LLM 调用 / 工具调用）
"""

from __future__ import annotations
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.resources import Resource
from dataclasses import dataclass


# ==================== Tracing 初始化 ====================

def setup_tracing(service_name: str = "agent-loop") -> trace.Tracer:
    """初始化 OpenTelemetry Tracer，导出到控制台"""
    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)
    # ConsoleSpanExporter 将 Span 打印到控制台（生产中替换为 OTLP Exporter）
    provider.add_span_processor(
        SimpleSpanProcessor(ConsoleSpanExporter())
    )
    trace.set_tracer_provider(provider)
    return trace.get_tracer("agent-loop-tracer")


# ==================== 数据模型 ====================

@dataclass
class ToolCallResult:
    """工具调用结果"""
    tool_name: str
    result: str
    success: bool


# ==================== 模拟工具 ====================

def search_code(query: str) -> ToolCallResult:
    """模拟代码搜索工具"""
    return ToolCallResult(
        tool_name="search_code",
        result=f"找到 3 个匹配 '{query}' 的文件",
        success=True,
    )


def edit_file(file_path: str, content: str = "") -> ToolCallResult:
    """模拟文件编辑工具"""
    return ToolCallResult(
        tool_name="edit_file",
        result=f"已修改 {file_path}",
        success=True,
    )


# 可用工具注册表
AVAILABLE_TOOLS = {
    "search_code": search_code,
    "edit_file": edit_file,
}


# ==================== 带 Tracing 的 Agent Loop ====================

class TracedAgentLoop:
    """
    带 OpenTelemetry Tracing 的 Agent Loop
    每个 Loop 迭代创建一个 Span，每个工具调用创建子 Span
    """

    def __init__(self, tracer: trace.Tracer, max_iterations: int = 3):
        self.tracer = tracer
        self.max_iterations = max_iterations

    def run(self, task: str) -> str:
        """
        执行 Agent 任务，整个 run 是一个 Trace
        每轮迭代是一个 Span，工具调用是子 Span
        """
        # 创建根 Span：整个任务执行
        with self.tracer.start_as_current_span(
            "agent.task",
            attributes={
                "agent.task": task,
                "agent.max_iterations": self.max_iterations,
            },
        ) as task_span:
            print(f"[Agent] 开始任务: {task}")
            result = "任务完成"
            task_span.set_attribute("agent.result", result)

            for i in range(self.max_iterations):
                # 每轮迭代创建一个 Span
                with self.tracer.start_as_current_span(
                    f"agent.loop.iteration_{i+1}",
                    attributes={
                        "agent.iteration": i + 1,
                    },
                ) as iter_span:
                    print(f"\n--- 第 {i+1} 轮 ---")

                    # Think：模拟 LLM 推理（子 Span）
                    llm_result = self._call_llm(task, i + 1)
                    iter_span.set_attribute(
                        "agent.llm_decision", llm_result
                    )

                    # Act：执行工具调用（子 Span）
                    if llm_result in AVAILABLE_TOOLS:
                        tool_result = self._call_tool(llm_result, i + 1)
                        iter_span.set_attribute(
                            "agent.tool_result", tool_result.result
                        )
                        iter_span.set_attribute(
                            "agent.tool_success", tool_result.success
                        )

                    # Observe：判断是否完成
                    if i + 1 >= self.max_iterations:
                        print(f"  [Observe] 达到最大轮次，结束")
                        iter_span.set_attribute("agent.completed", True)
                        break

            return result

    def _call_llm(self, task: str, iteration: int) -> str:
        """
        模拟 LLM 调用，创建子 Span 记录模型调用
        """
        with self.tracer.start_as_current_span(
            "agent.llm_call",
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.request.model": "gpt-5.2-codex",
                "gen_ai.usage.input_tokens": 500 + iteration * 100,
                "gen_ai.usage.output_tokens": 200 + iteration * 50,
            },
        ) as llm_span:
            # 模拟 LLM 决策：第 1 轮搜索，第 2 轮编辑，第 3 轮完成
            if iteration == 1:
                decision = "search_code"
            elif iteration == 2:
                decision = "edit_file"
            else:
                decision = "done"

            print(f"  [Think] LLM 决策: {decision}")
            llm_span.set_attribute("agent.llm_output", decision)
            return decision

    def _call_tool(
        self, tool_name: str, iteration: int
    ) -> ToolCallResult:
        """
        执行工具调用，创建子 Span 记录工具执行
        """
        with self.tracer.start_as_current_span(
            f"agent.tool_call.{tool_name}",
            attributes={
                "tool.name": tool_name,
                "tool.iteration": iteration,
            },
        ) as tool_span:
            print(f"  [Act] 调用工具: {tool_name}")
            tool_fn = AVAILABLE_TOOLS[tool_name]
            result = tool_fn("user_query" if tool_name == "search_code" else "src/main.py")

            if not result.success:
                tool_span.set_status(
                    trace.Status(trace.StatusCode.ERROR, "工具执行失败")
                )

            tool_span.set_attribute("tool.success", result.success)
            tool_span.set_attribute("tool.result", result.result)
            print(f"  [Observe] 工具返回: {result.result}")
            return result


# ==================== 运行演示 ====================

if __name__ == "__main__":
    # 初始化 Tracing
    tracer = setup_tracing("demo-agent")

    # 创建并运行 Agent
    agent = TracedAgentLoop(tracer=tracer, max_iterations=3)
    result = agent.run("修复 src/main.py 中的 bug")

    print(f"\n最终结果: {result}")
```

### 代码设计要点

三层 Span 层级：根 Span（agent.task，整个任务）→ 迭代 Span（agent.loop.iteration_N，每轮 Loop）→ 子 Span（agent.llm_call 或 agent.tool_call.X，LLM 调用或工具调用）——与第四节中的 Span 设计图一致

GenAI 语义规范属性：LLM 调用 Span 使用 gen_ai.operation.name、gen_ai.request.model、gen_ai.usage.input_tokens、gen_ai.usage.output_tokens 等标准属性——与 OpenTelemetry GenAI 语义规范一致

- 自定义业务属性：每个 Span 携带 agent.iteration、agent.llm_decision、tool.name 等自定义属性——用于业务级查询和过滤
- 错误状态记录：工具调用失败时通过 set_status(ERROR) 标记 Span——在 Jaeger 中会显示为红色节点
- ConsoleSpanExporter：将 Span 导出到控制台便于演示；生产环境替换为 OTLPSpanExporter 即可导出到 Jaeger、Arize Phoenix 等后端
- 运行输出预览

执行上述代码，控制台输出分两部分——Agent 的执行日志和 OpenTelemetry 导出的 Span 数据：

```json
[Agent] 开始任务: 修复 src/main.py 中的 bug

--- 第 1 轮 ---
  [Think] LLM 决策: search_code
  [Act] 调用工具: search_code
  [Observe] 工具返回: 找到 3 个匹配 'user_query' 的文件

--- 第 2 轮 ---
  [Think] LLM 决策: edit_file
  [Act] 调用工具: edit_file
  [Observe] 工具返回: 已修改 src/main.py

--- 第 3 轮 ---
  [Think] LLM 决策: done
  [Observe] 达到最大轮次，结束

最终结果: 任务完成

# 以下为 OpenTelemetry ConsoleSpanExporter 输出的 Span 数据（简化）：
{
  "name": "agent.task",
  "attributes": {"agent.task": "修复 src/main.py 中的 bug", "agent.result": "任务完成"}
  └── "agent.loop.iteration_1" {"agent.iteration": 1, "agent.llm_decision": "search_code"}
      ├── "agent.llm_call" {"gen_ai.request.model": "gpt-5.2-codex", "gen_ai.usage.input_tokens": 600}
      └── "agent.tool_call.search_code" {"tool.name": "search_code", "tool.success": true}
  └── "agent.loop.iteration_2" {"agent.iteration": 2, "agent.llm_decision": "edit_file"}
      ├── "agent.llm_call" {"gen_ai.request.model": "gpt-5.2-codex", "gen_ai.usage.input_tokens": 700}
      └── "agent.tool_call.edit_file" {"tool.name": "edit_file", "tool.success": true}
  └── "agent.loop.iteration_3" {"agent.iteration": 3, "agent.completed": true}
      └── "agent.llm_call" {"gen_ai.request.model": "gpt-5.2-codex", "gen_ai.usage.input_tokens": 800}
}
```

Span 嵌套结构与第四节中的 Span 层级设计图完全对应：根 Span 包含 3 个迭代 Span，每个迭代 Span 包含 LLM 调用子 Span 和工具调用子 Span。在生产环境中，将这些 Span 导出到 Jaeger，就能看到完整的 Agent 执行瀑布图。

后端类比：这段代码的架构 ≈ 给 Spring Boot 应用添加 OpenTelemetry 埋点。setup_tracing() ≈ 配置 OTel SDK 和 Exporter；start_as_current_span() ≈ @WithSpan 注解；gen_ai.* 属性 ≈ http.method、http.status_code 等标准 HTTP 属性。后端工程师已经在做这件事——只是属性名从 http.* 变成了 gen_ai.*。

## 八、总结与下篇预告

### 本文核心要点

Agent 可观测性是"给 Agent 装上黑匣子"的系统工程。我们通过七个层次建立了完整的认知闭环：

```text
问题定义 → Agent 出问题时没有堆栈追踪，失败的是推理
    ↓
范式转变 → 从"调试代码"到"调试推理"，观测数据是真相来源
    ↓
三支柱适配 → Tracing（推理链路）/ Metrics（token+业务指标）/ Logging（会话聚合）
    ↓
三层原语 → Run（单步）→ Trace（完整轨迹）→ Thread（多轮会话）
    ↓
Trace Analyzer → 从追踪数据中自动提取失败模式，类似 Boosting
    ↓
OTel 落地 → GenAI 语义规范 + Span 层级映射 + 工具生态
    ↓
可观测性注入 → 把观测能力变成工具，让 Agent 自己"看监控"自我调试
    ↓
代码落地 → OpenTelemetry 为 Agent Loop 添加三层 Span 埋点
```

一句话总结：Agent 可观测性的本质是"把分布式追踪、Prometheus 监控、ELK 日志分析迁移到 Agent 场景"——但有两个关键新挑战：第一，Agent Tracing 需要记录完整推理过程（数据量远超传统追踪）；第二，"可观测性注入"让 Agent 自己能查监控、读日志、看 Trace 来自我修复——这是 Agent 独有的新模式，传统系统无直接对应。后端工程师在可观测性上的经验可以直接迁移，只需补充 GenAI 语义规范和 Agent 特有的观测原语。
