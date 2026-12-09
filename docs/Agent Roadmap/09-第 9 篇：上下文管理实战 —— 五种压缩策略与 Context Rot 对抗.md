# 第 9 篇：上下文管理实战 —— 五种压缩策略与 Context Rot 对抗

系列定位：面向有 3+ 年经验的后端开发者，从零构建 Agent Harness 工程能力体系

上一篇回顾：[第 8 篇]我们拆解了单 Agent vs 多 Agent 的拆分决策与编排模式，解决了"何时拆、怎么编排"的问题

本篇核心问题：上下文窗口是稀缺资源（即使 200K token 也会耗尽），如何让 Agent 在有限窗口内保持高效？

## 一、场景切入：被"遗忘"的关键决策

你正在用 Agent 执行一个复杂的微服务重构任务。任务进行到第 50 轮时，发生了一件令人困惑的事——

Agent 在第 3 轮就确认了"所有服务间通信必须使用 gRPC 而非 REST"这一架构决策。但到了第 50 轮，它突然开始用 REST 风格编写新接口。你翻看上下文，发现那条关键决策被"淹没"在第 5 轮和第 10 轮之间大量的工具输出、代码片段和中间推理之中。Agent 并非"故意忽略"它——而是上下文已经膨胀到 18 万 token，那条决策恰好落在了注意力最薄弱的位置。

这就是 Context Rot（上下文腐烂）：随着对话变长，关键信息在上下文中的位置逐渐"腐烂"，模型的注意力无法有效覆盖，导致性能持续衰减。

这不是个例。Stanford/UC Berkeley 的研究系统性地证实了这一现象，而 Claude Code 团队在生产环境中用五级压缩策略与之对抗。本文将从问题本质出发，逐步拆解五种压缩策略、内容存活规则、生产级策略矩阵，最后用代码实现一个可用的上下文管理器。

## 二、Context Rot：上下文为什么会"腐烂"

### 2.1 "Lost in the Middle"——注意力机制的 U 型曲线

2023 年，Nelson F. Liu 等人（Stanford、UC Berkeley、Samaya AI）发表了论文 Lost in the Middle: How Language Models Use Long Contexts，揭示了一个反直觉的现象：

模型对上下文开头和结尾的信息敏感度最高，对中间位置的信息注意力显著衰减——即使这些模型是专门为长上下文设计的。

实验表明，当关键信息被放在长上下文的中间位置时，任务失败率可提高 30% 以上。性能曲线呈现明显的 U 型：两头高、中间低。

后端类比：这就像缓存置换算法中的"最不经常使用"（LFU）——但这里不是你主动选择淘汰哪些数据，而是模型的注意力机制天然倾向于"忽略中间"。你无法控制 LLM 的注意力分布，但你可以控制信息在上下文中的位置和存活时间。

### 2.2 LLM Summarization 的隐藏代价

面对上下文膨胀，最直觉的方案是"让 LLM 自己做摘要"。但这条路有两个隐藏问题：

问题一：掩盖自然停止信号。 当 LLM 对历史做 summarization 时，它会将冗长的工具输出压缩成简洁的叙述。但 Agent 的"停止信号"——即"任务已完成，可以输出最终答案"——往往隐藏在对话的细节中。Summarization 抹平了这些细节，使 Agent 丧失了判断"是否该停"的依据，导致推理轨迹不必要地延长 13-15%。不是更准确了，只是更"懒"了——在错误的方向上走得更远。

问题二：摘要本身的失真。 LLM 做 summary 时会"创造性"地重组信息，可能丢失关键因果关系。比如 Agent 在第 10 轮发现了一个 bug 的根因，但在 summary 中被压缩为"发现并修复了一些问题"——根因信息丢失了，后续遇到类似问题时无法参考。

### 2.3 JetBrains 的反直觉发现：简单即是美

2025 年，JetBrains Research 在 NeurIPS DL4C Workshop 上发表了论文 The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for Agent Context Management。

他们对比了两种上下文管理方案：

| 方案                | 机制                                       | 成本                          | 效果                              |
|---------------------|--------------------------------------------|-------------------------------|-----------------------------------|
| Observation Masking | 滑动窗口，直接清除旧的观察结果（工具输出） | 极低（无额外 API 调用）       | 与 LLM summarization 持平甚至更优 |
| LLM Summarization   | 用 LLM 对历史对话生成摘要                  | 高（每次压缩需一次 API 调用） | 效果好，但成本高 2 倍以上         |

核心发现：简单的 observation masking（直接清除旧工具输出）在 SWE-agent 基准测试上匹配甚至超越了 LLM summarization，同时将成本降低了一半以上。

这挑战了"越复杂越好"的直觉——有时候，最简单的方案也是最有效的。

后端类比：这就像 JVM GC 策略的选择。你以为用了 G1 GC（复杂、精密）就一定比 Serial GC（简单、粗暴）好？在特定场景下，简单的策略反而更快、更稳定。上下文管理也是同理。

## 三、Claude Code 五种 Compaction 策略

Claude Code 是目前上下文管理最成熟的工程实践之一。它没有押注单一策略，而是构建了一套从廉价到昂贵的成本阶梯——总是先尝试最便宜的方案，迫不得已才用最贵的。

策略一：Snip —— 第一道防线

- 机制：直接删除超过窗口的旧消息段，不做任何摘要。
- 定位：最轻量的修剪操作。当上下文略超阈值时，Snip 会移除最旧的历史消息段，释放 token 空间。
- 特点：零 API 调用、零信息保留——删了就是删了。但速度快，适合处理那些"反正也不会再看"的早期消息。

后端类比：Snip ≈ Eden 区的 Minor GC——快速清理年轻代中确定不再使用的对象，代价低。

### 策略二：Microcompact —— 懒加载式压缩

- 机制：将旧的工具输出（文件内容、shell 输出、grep 结果等）存到磁盘，上下文中只保留一个摘要占位符（如 [Old tool result content cleared]）。模型需要时可以重新读取原始内容。
- 定位：这是最精妙的策略。它不是"删除信息"，而是"信息降级"——从昂贵的上下文窗口降级到廉价的磁盘存储。

实现细节：

- 只有特定工具的结果可以被 microcompact（Read、Bash、Grep、Glob、WebSearch 等）
- 自定义 MCP 工具的结果不会被清除（因为无法预知其重要性）
- 保留最近 5 条工具结果的完整内容
- 时间触发：如果距上次 assistant 消息超过 60 分钟（服务端缓存 TTL），触发 microcompact

后端类比：Microcompact ≈ 操作系统虚拟内存——内存不够时，把不活跃的页面换到磁盘（swap），需要时再换回来。上下文窗口是 RAM，磁盘存储是 swap space。

策略三：Context Collapse —— 渐进折叠

机制：对旧的对话段落做渐进式压缩，保留关键决策点，丢弃冗余的中间过程。

定位：介于 Microcompact 和 Autocompact 之间的中间策略。比 Microcompact 保留更多信息（不只是工具输出，还包括对话段落），比 Autocompact 更轻量（不做全对话 summarization）。

Claude Code 的实际实现（Session Memory Compact 变体）：使用后台持续更新的 session memory 文件替代旧消息。不需要额外的 LLM 调用，零 API 成本。

后端类比：Context Collapse ≈ 日志轮转（log rotation）——保留最近的完整日志，将旧日志压缩归档，关键日志节点保留索引。

策略四：Autocompact —— 全对话 Summarization

机制：当 token 使用量达到有效窗口的约 95% 时（具体为距有效窗口上限仅剩 13K token），自动 fork 一个子 Agent 对整个对话生成结构化摘要。

这是 Claude Code 上下文管理的核心策略。 它的精妙之处在于摘要的结构化设计——不是简单的"把对话缩短"，而是生成一个 9 段式结构化摘要：

| 段落                       | 内容                             | 为什么重要                   |
|----------------------------|----------------------------------|------------------------------|
| 1. Primary Request         | 用户的所有明确请求和意图         | 防止任务目标漂移             |
| 2. Key Technical Concepts  | 涉及的技术、框架、设计模式       | 保持技术上下文连续性         |
| 3. Files and Code Sections | 检查/修改/创建的文件及代码片段   | 代码变更可追溯               |
| 4. Errors and Fixes        | 遇到的每个错误及解决方式         | 避免重复踩坑                 |
| 5. Problem Solving         | 已解决和正在解决的问题           | 推理链不中断                 |
| 6. All User Messages       | 逐条列出所有非工具结果的用户消息 | 唯一无法从工具调用推断的信息 |
| 7. Pending Tasks           | 已分配但未完成的任务             | 防止遗漏                     |
| 8. Current Work            | 压缩前正在做什么                 | 实现无缝续接                 |
| 9. Optional Next Step      | 直接对齐最近用户请求的下一步     | 恢复执行方向                 |

为什么第 6 段（All User Messages）至关重要：工具调用记录能反映 Agent 做了什么，但无法反映用户想要什么。如果没有逐条保留用户消息，模型会"幻觉"出一个看似连贯但与实际不符的任务叙述。

熔断器机制：如果 Autocompact 连续失败 3 次（网络超时、压缩请求本身过长等），熔断器触发，停止重试。代码注释中坦言：在加入熔断器之前，一个失败模式每天全球浪费约 25 万次 API 调用。

后端类比：Autocompact ≈ Full GC（Mark-Compact）——遍历整个堆，标记存活对象，压缩整理。代价高，但效果最彻底。9 段式摘要 ≈ GC 后的存活对象集，只保留"可达"的关键信息。

### 策略五：Reactive Compact —— 最后的逃生舱

- 机制：当 API 返回 413（prompt too long）错误时触发。从对话尾部开始逐轮剥离，直到请求能在窗口内放下。
- 定位：这是"所有其他策略都失败后"的应急方案。最激进、信息损失最大，但保证 Agent 不会因上下文过长而完全卡死。

后端类比：Reactive Compact ≈ OOM Killer——当系统内存耗尽时，强制杀死进程以保全系统运行。不优雅，但必要。

### 五种策略对比总结

| 策略             | 触发条件     | API 成本             | 信息保留           | 后端类比     |
|------------------|--------------|----------------------|--------------------|--------------|
| Snip             | 略超阈值     | 零                   | 最低（直接删除）   | Minor GC     |
| Microcompact     | 工具输出过大 | 零                   | 中（降级到磁盘）   | 虚拟内存换页 |
| Context Collapse | 渐进压力     | 零（session memory） | 较高（保留关键段） | 日志轮转     |
| Autocompact      | ~95% 容量    | 一次 API 调用        | 最高（9 段摘要）   | Full GC      |
| Reactive Compact | API 413      | 零（纯裁剪）         | 极低（尾部剥离）   | OOM Killer   |

## 四、压缩后内容存活规则

压缩不是"随机删除"，而是有原则的取舍。以下是 Claude Code 生产环境验证的存活规则：

一定保留

- 用户原始请求：任务目标不可丢失。Autocompact 的第 1 段和第 6 段专门保留这些。
- 关键代码变更：哪些文件被修改了、修改了什么。第 3 段保留文件名和代码片段。
- 架构决策：技术选型、设计模式、约束条件。第 2 段保留这些。
- 当前工作状态：压缩前正在做什么。第 8 段确保无缝续接。
- 可以丢失

详细的早期指令：如果已持久化到 CLAUDE.md（项目宪法文件），每轮会话自动重新注入，不受压缩影响。

中间工具输出的原始数据：文件读取的完整内容、grep 的完整结果——这些可以降级到磁盘（Microcompact）或直接清除（Observation Masking）。

- 冗余的推理过程：Agent 的中间思考链，如果结论已记录，过程可以丢弃。
- 缓解策略：持久化到 CLAUDE.md
- 这是最关键的工程实践：把不能丢的规则写进 CLAUDE.md，而不是依赖上下文记忆。

CLAUDE.md 在每轮会话开始时自动注入到 System Prompt 中，不受任何压缩策略影响。它相当于"每次 GC 后自动重建的根对象集"——无论上下文怎么压缩，这些规则永远存在。

后端类比：CLAUDE.md ≈ 配置中心 + 环境变量。无论应用重启多少次，配置中心的规则总是会被重新加载。上下文压缩就像应用重启——CLAUDE.md 是"重启不变量"。

## 五、生产级策略矩阵

Claude Code 的五级策略是一套完整的体系，但生产环境中你不必照搬全部。以下是五种通用策略的选型矩阵：

| 策略                      | Token 节省       | 信息保留                 | 实现复杂度        | 适用场景           |
|---------------------------|------------------|--------------------------|-------------------|--------------------|
| Compaction（全对话摘要）  | 高（60-80%）     | 高（结构化摘要）         | 高（需 LLM 调用） | 长会话、复杂任务   |
| Observation Masking       | 中（40-60%）     | 中（丢失工具输出）       | 低（滑动窗口）    | 工具密集型任务     |
| JIT Retrieval（即时检索） | 高（按需加载）   | 高（完整保留，用时才取） | 中（需检索系统）  | 知识密集型任务     |
| Tool Result Clearing      | 中（30-50%）     | 低（结果丢失）           | 极低（直接清除）  | 短期任务、快速原型 |
| Sub-agent Delegation      | 高（隔离上下文） | 高（各自独立）           | 高（需编排框架）  | 多步骤并行任务     |

选型原则：

- 先用最简单的（Observation Masking / Tool Result Clearing）
- 不够再用 Microcompact（工具输出降级到磁盘）
- 长会话才上 Autocompact（全对话摘要）
- 跨会话任务必须配 CLAUDE.md + JIT Retrieval
- 多步骤任务考虑 Sub-agent Delegation（每个子 Agent 独立上下文）

## 六、ACON：失败驱动的压缩优化

前面讨论的策略都是"通用规则"——对所有任务一视同仁。但不同任务需要保留的信息类型不同。ACON（Agent Context OptimizatioN）研究提出了一种失败驱动的压缩优化方法。

核心思想

ACON 的洞察是：与其猜测压缩时该保留什么，不如从失败中学习。

工作流程：

- 收集失败对：找到"完整上下文成功、压缩上下文失败"的任务对
- 对比分析：用强 LLM 分析压缩丢失了什么关键信息导致失败
- 更新压缩指南：将"这类信息必须保留"的规则写入压缩 prompt
- 蒸馏小模型：将优化后的压缩器蒸馏到小模型，降低运行成本
- 实验结果

在 AppWorld、OfficeBench 和 Multi-objective QA 三个基准测试上：

| 指标       | 结果                               |
|------------|------------------------------------|
| Token 缩减 | 26%-54%（峰值 token）              |
| 准确率保持 | 95%+                               |
| 方法       | 无梯度优化（可直接应用于闭源模型） |

后端类比：ACON ≈ 自适应 GC 策略。传统 GC 用固定的分代策略，而自适应 GC（如 Java 的 ZGC）会根据运行时对象存活模式动态调整。ACON 根据任务失败模式动态调整压缩策略——不是"一刀切"，而是"对症下药"。

## 七、后端视角映射：上下文管理 ≈ 内存管理

如果你是后端工程师，理解 Agent 上下文管理最好的方式就是类比 JVM 内存管理。两者的核心挑战完全一致：在有限的内存（上下文窗口）中，让进程（Agent）高效运行，同时管理好对象的分配、晋升和回收。

| Agent 上下文管理                   | JVM 内存管理                  | 共同原则                       |
|------------------------------------|-------------------------------|--------------------------------|
| 上下文窗口（200K token）           | 堆内存（如 4GB）              | 有限资源，需要管理             |
| 消息列表                           | 对象图                        | 随时间增长，需要回收           |
| Snip（快速剪除）                   | Minor GC（Eden 区清理）       | 快速、低代价、清理年轻代       |
| Microcompact（工具输出降级到磁盘） | 虚拟内存换页（swap）          | 内存不够时，不活跃数据换到磁盘 |
| Context Collapse（渐进折叠）       | 日志轮转 / Old GC             | 中等代价，压缩旧数据           |
| Autocompact（全对话摘要）          | Full GC（Mark-Compact）       | 高代价、全量整理、暂停时间长   |
| Reactive Compact（413 应急）       | OOM Killer                    | 最后手段，强制回收             |
| CLAUDE.md（每轮重新注入）          | 配置中心 / 环境变量           | 重启不变量，GC 后自动恢复      |
| JIT Retrieval（按需检索）          | 数据库懒加载                  | 用的时候才查，不提前加载       |
| ACON（失败驱动优化）               | 自适应 GC（ZGC / Shenandoah） | 根据运行时行为动态调整策略     |
| "Lost in the Middle"               | 缓存局部性原理                | 位置影响访问效率               |

核心洞察：后端工程师在内存管理上积累了数十年的经验——分代回收、晋升策略、懒加载、预读取、内存池化——这些几乎都可以一对一映射到 Agent 上下文管理。你不是在学一个全新的领域，而是在已有的知识树上嫁接新枝。

## 八、代码实战：带自动压缩策略的上下文管理器

下面用 Python 实现一个最小化但可用的上下文管理器，涵盖四种核心压缩策略：

```python
"""
上下文管理器 —— 带自动压缩策略
模拟 Claude Code 的多级 Compaction 机制
"""

import json
import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class CompactionStrategy(Enum):
    """压缩策略枚举"""
    SNIP = "snip"                # 快速剪除旧消息
    MICROCOMPACT = "microcompact"  # 工具输出降级为摘要
    AUTOCOMPACT = "autocompact"   # 全对话 summarization
    REACTIVE = "reactive"          # 413 应急裁剪


class MessageRole(Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class Message:
    """消息结构"""
    role: MessageRole
    content: str
    tokens: int = 0
    is_tool_result: bool = False
    # 标记是否为关键消息（用户请求、架构决策等），压缩时保留
    is_critical: bool = False
    # 工具输出的磁盘缓存路径（Microcompact 后填充）
    disk_path: Optional[str] = None

    def __post_init__(self):
        if self.tokens == 0:
            # 粗略估算：1 token ≈ 4 字符（中文约 2 字符/token）
            self.tokens = max(1, len(self.content) // 3)


class ContextManager:
    """
    上下文管理器

    设计理念（对标 JVM 内存管理）：
    - 上下文窗口 = 堆内存
    - 消息列表 = 对象图
    - 压缩策略 = GC 策略（从轻量到重量）
    - CLAUDE.md = 配置中心（每轮重新注入，不受 GC 影响）
    """

    def __init__(self, max_tokens: int = 200_000, claude_md: str = ""):
        self.max_tokens = max_tokens
        # 有效窗口 = 总窗口 - 预留摘要输出空间（对标 Claude Code 的 20K 预留）
        self.effective_window = max_tokens - 20_000
        # Autocompact 触发阈值（有效窗口的 95%）
        self.autocompact_threshold = int(self.effective_window * 0.95)
        # Snip 触发阈值（有效窗口的 80%）
        self.snip_threshold = int(self.effective_window * 0.80)
        # 熔断器：连续失败计数
        self.consecutive_failures = 0
        self.max_failures = 3
        # CLAUDE.md 内容（每轮重新注入，相当于配置中心）
        self.claude_md = claude_md
        # 消息列表
        self.messages: list[Message] = []
        # 压缩统计
        self.compaction_stats = {
            "snip": 0,
            "microcompact": 0,
            "autocompact": 0,
            "reactive": 0,
        }

    def add_message(self, role: MessageRole, content: str,
                    is_tool_result: bool = False, is_critical: bool = False):
        """添加消息"""
        msg = Message(
            role=role,
            content=content,
            is_tool_result=is_tool_result,
            is_critical=is_critical,
        )
        self.messages.append(msg)
        # 每次添加后检查是否需要压缩
        self._check_and_compact()

    def get_total_tokens(self) -> int:
        """计算当前总 token 数"""
        base = sum(m.tokens for m in self.messages)
        if self.claude_md:
            base += len(self.claude_md) // 3
        return base

    def _check_and_compact(self):
        """检查并执行压缩（成本阶梯：从便宜到昂贵）"""
        total = self.get_total_tokens()

        # 第一级：Snip（快速剪除）
        if total > self.snip_threshold:
            freed = self._snip()
            if freed > 0:
                self.compaction_stats["snip"] += 1
                total = self.get_total_tokens()
                if total <= self.autocompact_threshold:
                    return

        # 第二级：Microcompact（工具输出降级到磁盘）
        if total > self.snip_threshold:
            freed = self._microcompact()
            if freed > 0:
                self.compaction_stats["microcompact"] += 1
                total = self.get_total_tokens()
                if total <= self.autocompact_threshold:
                    return

        # 第三级：Autocompact（全对话摘要）
        if total > self.autocompact_threshold:
            if self.consecutive_failures < self.max_failures:
                freed = self._autocompact()
                if freed > 0:
                    self.compaction_stats["autocompact"] += 1
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1

    def _snip(self) -> int:
        """
        Snip 策略：直接删除最旧的非关键消息
        对标 JVM Minor GC —— 快速清理年轻代
        """
        freed = 0
        # 从最旧的消息开始删除，跳过关键消息
        i = 0
        while i < len(self.messages) and self.get_total_tokens() > self.snip_threshold:
            msg = self.messages[i]
            if not msg.is_critical and msg.role != MessageRole.SYSTEM:
                freed += msg.tokens
                self.messages.pop(i)
            else:
                i += 1
        return freed

    def _microcompact(self) -> int:
        """
        Microcompact 策略：工具输出内容存到磁盘，上下文保留摘要占位符
        对标操作系统虚拟内存换页
        """
        freed = 0
        # 保留最近 5 条工具结果
        tool_indices = [i for i, m in enumerate(self.messages) if m.is_tool_result]
        keep_recent = 5

        for idx in tool_indices[:-keep_recent] if len(tool_indices) > keep_recent else []:
            msg = self.messages[idx]
            if msg.disk_path is None and "[已压缩]" not in msg.content:
                # 模拟存到磁盘
                disk_key = hashlib.md5(
                    msg.content.encode()
                ).hexdigest()[:8]
                msg.disk_path = f"/tmp/agent_ctx/{disk_key}.json"

                original_tokens = msg.tokens
                # 替换为摘要占位符
                msg.content = f"[已压缩: 工具输出已存储到 {msg.disk_path}]"
                msg.tokens = max(1, len(msg.content) // 3)
                freed += original_tokens - msg.tokens

        return freed

    def _autocompact(self) -> int:
        """
        Autocompact 策略：全对话 summarization
        对标 JVM Full GC —— Mark-Compact

        生产环境中这里会 fork 子 Agent 生成 9 段式摘要
        本示例用简化版模拟
        """
        if len(self.messages) < 10:
            return 0

        before_tokens = self.get_total_tokens()

        # 构建结构化摘要（简化版 9 段式）
        summary_parts = []
        summary_parts.append("## Primary Request")
        # 保留所有关键用户消息
        user_msgs = [m for m in self.messages
                     if m.role == MessageRole.USER and m.is_critical]
        summary_parts.append("\n".join(m.content[:200] for m in user_msgs))

        summary_parts.append("\n## Key Decisions")
        # 保留所有标记为关键的消息
        critical_msgs = [m for m in self.messages if m.is_critical]
        summary_parts.append("\n".join(m.content[:200] for m in critical_msgs))

        summary_parts.append("\n## Current Work")
        # 保留最近 3 条消息的摘要
        recent = self.messages[-3:]
        summary_parts.append("\n".join(m.content[:200] for m in recent))

        summary_text = "\n\n".join(summary_parts)

        # 重建消息列表：System + CLAUDE.md + 摘要 + 最近消息
        system_msgs = [m for m in self.messages if m.role == MessageRole.SYSTEM]
        recent_msgs = self.messages[-5:]  # 保留最近 5 条

        self.messages = system_msgs + [
            Message(
                role=MessageRole.SYSTEM,
                content=f"[Context Summary]\n{summary_text}",
                is_critical=True,
            )
        ] + recent_msgs

        after_tokens = self.get_total_tokens()
        return before_tokens - after_tokens

    def reactive_compact(self):
        """
        Reactive Compact：API 413 时的应急裁剪
        对标 OOM Killer —— 强制回收，保系统运行
        """
        before = len(self.messages)
        # 从尾部逐轮剥离，只保留 System + 最近 2 条
        system_msgs = [m for m in self.messages if m.role == MessageRole.SYSTEM]
        recent = self.messages[-2:]
        self.messages = system_msgs + recent
        self.compaction_stats["reactive"] += 1
        return before - len(self.messages)

    def get_context_for_llm(self) -> list[dict]:
        """获取发送给 LLM 的上下文（含 CLAUDE.md 注入）"""
        context = []
        # CLAUDE.md 每轮注入（配置中心模式）
        if self.claude_md:
            context.append({
                "role": "system",
                "content": self.claude_md,
            })
        for msg in self.messages:
            context.append({
                "role": msg.role.value,
                "content": msg.content,
            })
        return context

    def get_stats(self) -> dict:
        """获取压缩统计"""
        return {
            "total_tokens": self.get_total_tokens(),
            "max_tokens": self.max_tokens,
            "usage_rate": f"{self.get_total_tokens() / self.max_tokens:.1%}",
            "message_count": len(self.messages),
            "compaction_stats": self.compaction_stats,
            "consecutive_failures": self.consecutive_failures,
        }


# ==================== 使用示例 ====================

if __name__ == "__main__":
    # 初始化上下文管理器
    # CLAUDE.md 作为"项目宪法"，每轮自动注入
    claude_md = """
    ## 项目规则
    - 所有服务间通信使用 gRPC
    - 代码注释使用中文
    - 测试覆盖率必须 > 80%
    """

    ctx = ContextManager(max_tokens=200_000, claude_md=claude_md)

    # 模拟 Agent 对话
    ctx.add_message(MessageRole.USER,
                    "重构用户服务，将 REST API 改为 gRPC",
                    is_critical=True)  # 标记为关键消息

    # 模拟大量工具调用（文件读取等）
    for i in range(100):
        ctx.add_message(MessageRole.ASSISTANT,
                        f"正在分析第 {i} 个文件的结构...")
        ctx.add_message(MessageRole.TOOL,
                        f"文件 src/service_{i}.py 的内容：\n"
                        + "x" * 2000,  # 模拟大文件内容
                        is_tool_result=True)

    # 添加更多关键决策
    ctx.add_message(MessageRole.ASSISTANT,
                    "架构决策：使用 Protocol Buffers 定义 gRPC 接口",
                    is_critical=True)

    # 继续模拟对话...
    for i in range(50):
        ctx.add_message(MessageRole.ASSISTANT,
                        f"正在实现第 {i} 个 gRPC 方法...")
        ctx.add_message(MessageRole.TOOL,
                        f"测试结果：PASS\n" + "y" * 500,
                        is_tool_result=True)

    # 打印统计
    stats = ctx.get_stats()
    print("=" * 60)
    print("上下文管理器统计报告")
    print("=" * 60)
    print(f"当前 Token 使用: {stats['total_tokens']:,} / {stats['max_tokens']:,}")
    print(f"使用率: {stats['usage_rate']}")
    print(f"消息数量: {stats['message_count']}")
    print(f"\n压缩策略触发统计:")
    for strategy, count in stats['compaction_stats'].items():
        if count > 0:
            print(f"  {strategy}: {count} 次")
    print(f"\n熔断器状态: {stats['consecutive_failures']}/{ctx.max_failures}")

    # 验证关键信息是否保留
    context = ctx.get_context_for_llm()
    has_grpc_decision = any("gRPC" in m["content"] for m in context)
    print(f"\n关键决策保留检查:")
    print(f"  'gRPC' 决策是否保留: {'是' if has_grpc_decision else '否'}")
    print(f"  CLAUDE.md 是否注入: {'是' if any('gRPC' in m['content'] for m in context[:1]) else '否'}")
```

### 代码设计要点

- 成本阶梯：_check_and_compact() 方法严格按 Snip → Microcompact → Autocompact 顺序触发，总是先试最便宜的
- 熔断器：连续失败 3 次后停止 Autocompact，避免雪崩
- CLAUDE.md 注入：get_context_for_llm() 每次调用都会注入 CLAUDE.md，不受压缩影响
- 关键消息保护：is_critical 标记的消息在 Snip 时被跳过
- 工具输出降级：Microcompact 将工具输出替换为占位符，原始内容存到磁盘

## 九、总结与下篇预告

### 本文核心要点

上下文管理是 Agent Harness 的"内存管理"——它决定了 Agent 能在多长的任务中保持高效。我们通过五个层次建立了完整的认知闭环：

```text
问题定义 → Context Rot 是什么？为什么 200K 窗口也会不够用？
    ↓
根因分析 → Lost in the Middle + Summarization 的隐藏代价
    ↓
工程方案 → Claude Code 五级压缩策略（成本阶梯）
    ↓
最佳实践 → 内容存活规则 + CLAUDE.md 持久化
    ↓
前沿探索 → ACON 失败驱动优化 + JetBrains 简单即是美
    ↓
后端映射 → 上下文管理 ≈ JVM 内存管理（一对一映射）
    ↓
代码落地 → 带自动压缩策略的上下文管理器
```

一句话总结：上下文管理不是"删掉旧消息"，而是"像 GC 管理内存一样管理注意力"——分代回收、懒加载、按需检索、持久化不变量，后端工程师已有的内存管理经验可以直接迁移。
