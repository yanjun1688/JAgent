# 第 13 篇：验证循环 —— 规则验证、视觉反馈与 LLM-as-Judge

系列定位：面向有 3+ 年经验的后端开发者，从零构建 Agent Harness 工程能力体系

上一篇回顾：[第 12 篇]我们拆解了安全防护体系——三层 Guardrails、Tripwire 机制、权限与推理分离原则，解决了"Agent 乱动手"的问题

本篇核心问题：Agent 说"我完成了"，你怎么知道它真的完成了？

## 一、场景切入：Agent 最常见的失败模式

你给 Agent 分配了一个任务："实现一个用户注册的 REST API"。Agent 很快返回了结果——一个看起来结构完整的 Python 文件，有路由定义、有数据库模型、有参数校验。它自信地宣布："任务已完成。"

但你仔细一看：

- 没有写测试——连一个基本的 happy path 测试都没有
- 没有处理错误——数据库连接失败时直接 500，没有 try-catch
- 没有考虑边界条件——邮箱格式校验用了简单正则，漏掉了 Unicode 邮箱
- 没有对照规格——任务要求返回 JSON，Agent 返回了 XML

这不是个别现象。LangChain 团队在 2026 年 2 月的博客中直言，他们在 Terminal Bench 2.0 基准测试中发现的最常见失败模式是：Agent 写完代码后，重新读一遍自己的代码，确认"看起来没问题"，然后停止执行——而非运行测试来验证。博客紧接着指出，测试是自主编程的关键组成部分，它既验证整体正确性，又为 Agent 提供迭代改进的信号。

问题很清楚了：Agent 天生倾向于"写完就停"，而不是"写完就验"。验证不是 Agent 的自然行为，必须通过 Harness 强制注入。本文将拆解 Plan-Build-Verify-Fix 强制闭环、三种验证方法、Guides vs Sensors 框架、推理三明治策略、自我验证偏差与 Agent 互审机制，最后用代码实现一个完整的验证循环。

## 二、Plan-Build-Verify-Fix 强制闭环

### 2.1 为什么需要强制闭环

模型天生是"自我改进机器"——给它反馈，它能在同一次运行中迭代改进。但问题在于：模型没有自然倾向进入这个"构建-验证"循环。

LangChain 的解法是在系统提示词中强制一个四步工作流，配合 PreCompletionChecklistMiddleware——在 Agent 宣告"完成"之前，强制拦截，要求先跑验证。

### 2.2 四步闭环详解

### Step 1: Planning & Discovery（规划与发现）

Agent 读取任务描述，扫描代码库，建立执行计划。关键：计划中必须包含"如何验证解决方案"——不是事后想，而是规划阶段就想好验证策略。

### Step 2: Build（构建）

按照计划实现代码，同时构建测试。测试不是事后补的，而是和代码同步写的。要覆盖 happy path（正常流程）和 edge cases（边界条件）。

### Step 3: Verify（验证）

运行测试，读取完整输出，对照任务规格检查——注意：不是对照 Agent 自己生成的代码，而是对照原始任务规格。这一步是整个闭环的关键：Verify 必须能"失败"。如果测试不通过，闭环回到 Fix，不能宣布完成。

### Step 4: Fix（修复）

测试失败时，分析错误日志，回溯到原始规格，修复问题，回到 Verify。关键：每次修复后重新运行全部测试，而不只是修复的那一条——防止修复引入回归。这是 TDD 和 CI/CD 中的标准实践：一个修复可能引入新的失败，只有全量回归测试才能捕获。

### 2.3 PreCompletionChecklistMiddleware

LangChain 在四步闭环之外还加了一道"出口检查"：PreCompletionChecklistMiddleware 在 Agent 每次尝试退出时拦截，提醒它对照任务规格运行一遍验证。

LangChain 将这一机制类比为 Ralph Wiggum Loop 模式——用一个 hook 强制 Agent 在退出前继续执行验证。

后端类比：Plan-Build-Verify-Fix ≈ TDD（测试驱动开发）的自动化版本。TDD 的 Red-Green-Refactor 循环（写测试→写代码→重构）与 Build-Verify-Fix 循环本质相同：都是"先定义正确性标准，再实现，再验证"。区别在于 TDD 是人手动执行，而这里是由 Harness 自动强制。

## 三、三种验证方法

不同类型的任务需要不同的验证方法。没有银弹——选错验证方法比不验证更危险。

### 3.1 基于规则的验证（最可靠）

- 方法：单元测试、集成测试、Linter、Type checker。
- 特征：确定性——相同输入永远产生相同结果。这是唯一能做到 100% 可重复的验证方法。
- 适用场景：代码正确性验证。LangChain 在实践中发现，强制 Agent 对照程序化测试验证自己的工作，是避免代码"质量熵增"（slop buildup）的最有效策略。

LangChain 还在系统提示词中特别强调：任务规格中提到的文件路径必须严格遵守，因为解决方案会在自动化评分步骤中被执行。提示词中还要求关注边界条件，防止 Agent 只检查"快乐路径"。

后端类比：基于规则的验证 ≈ CI/CD Pipeline。编译→单元测试→集成测试→Lint→覆盖率检查，每一步都是确定性的 pass/fail 判断。

### 3.2 视觉反馈验证（适合前端/UI 任务）

- 方法：用 Playwright/Puppeteer 截图，让 Agent "看到"渲染结果。
- 为什么需要：有些 Bug 从代码层面看不出来——元素错位、颜色对比度不足、响应式布局断裂。视觉反馈让 Agent 能识别并修复这类"仅从代码看不出"的问题。

Anthropic 在 Claude Agent SDK 文档中明确推荐：当 Agent 完成视觉任务（如前端开发）后，应该截图查看渲染结果，对比预期效果。Claude Code Desktop 进一步集成了实时预览功能——Agent 启动本地开发服务器，在内嵌浏览器中自动截图、检查 DOM、点击元素、填写表单，发现并修复视觉问题。

后端类比：视觉反馈验证 ≈ 视觉回归测试（Visual Regression Testing）。后端工程师可能不太熟悉，但在前端工程中，Percy、Applitools 等工具做的就是同一件事：截图→对比基线→标记差异。区别在于传统工具是给人看的，这里是给 Agent 看的。

### 3.3 LLM-as-Judge（检测语义问题）

- 方法：用一个独立的"评审 Agent"评估输出质量。
- 适用场景：开放式任务——"这篇文章写得好不好"、"这个 API 设计是否合理"、"这段代码是否易维护"。这类任务没有确定性的 pass/fail 标准，需要语义判断。

关键问题——自我偏好偏差：2024-2025 年的多项研究发现，LLM 作为评审时存在系统性偏差：模型会给自己生成的内容打更高分（self-preference bias），同家族模型之间也会互相偏袒（family bias）。Zheng 等人（2024）的量化研究显示，评审模型对自己家族的输出偏好幅度达 10%-25%。

更严重的问题——内在自我纠错的不可靠性：2025-2026 年的研究一致表明，让 LLM 仅凭自身内部反馈来"检查自己的工作"，不依赖外部信号（测试结果、检索验证、工具输出对比），会导致性能下降。Self-Correction Bench 的实验显示，LLM 纠正自身错误的平均失败率达 64.5%，但能可靠地修复来自外部来源的相同错误——研究者将此称为"自我纠错盲点"（Self-Correction Blind Spot）。

后端类比：LLM-as-Judge ≈ 自动化 Code Review。就像 SonarQube 用规则引擎检测代码异味，LLM-as-Judge 用语言模型检测语义问题。但两者有本质区别：SonarQube 是确定性的（规则匹配），LLM-as-Judge 是概率性的（模型推理），因此需要更谨慎地设计评审 prompt 和对抗机制。

#### 三种验证方法对比

| 维度     | 基于规则       | 视觉反馈                | LLM-as-Judge            |
|----------|----------------|-------------------------|-------------------------|
| 确定性   | 100% 确定      | 半确定（截图+LLM 分析） | 概率性（有偏差）        |
| 适用场景 | 代码正确性     | UI/视觉回归             | 开放式语义判断          |
| 成本     | 低（本地执行） | 中（截图+多模态推理）   | 高（额外 LLM 调用）     |
| 可靠性   | 最高           | 中高                    | 中（需对抗设计）        |
| 后端类比 | CI/CD Pipeline | 视觉回归测试            | SonarQube + 人工 Review |

## 四、Guides vs Sensors 框架

Thoughtworks 在 2026 年 7 月发表的"The operating system for enterprise AI"中，提出了 Guides（指南）与 Sensors（传感器）框架，这是目前对 Agent 验证体系最清晰的分类。

### 4.1 Guides（指南）—— 前馈控制

Guides 是行动前引导 Agent 的控制机制。它们在 Agent 做事之前就告诉它"应该怎么做"。

- 编码规范、测试要求、架构约束
- 实现方式：在 System Prompt 中写明，或用 Linter 规则强制
- Thoughtworks 的定义："Guides are feedforward controls. They anticipate what the agent needs before it acts."（指南是前馈控制，在 Agent 行动前预判其需求）

### 4.2 Sensors（传感器）—— 反馈控制

Sensors 是行动后观察 Agent 输出的控制机制。它们在 Agent 做完事后检查"做得对不对"。

- 运行测试、检查覆盖率、安全扫描、架构适应度函数
- 实现方式：在验证阶段自动执行
- Thoughtworks 的定义："Sensors are feedback controls. They observe agent outputs and trigger correction before those outputs create risk."（传感器是反馈控制，观察 Agent 输出并在其造成风险前触发纠正）

### 4.3 核心原则：Guides 和 Sensors 必须配对设计

Thoughtworks 强调了一个关键原则：Guides 和 Sensors 必须一起设计。原文说道："A guide that tells an agent to follow a rule, paired with a sensor that never checks the rule, isn't a control system — it's theater."（一条 Guide 告诉 Agent 遵循某条规则，却没有配对的 Sensor 来检查这条规则是否被遵守——这不是控制系统，这是"表演"。）

Thoughtworks 进一步将 Guides 和 Sensors 与"确定性 vs 概率性"交叉，形成四种控制模式：

| 控制类型        | 确定性                                | 概率性                            |
|-----------------|---------------------------------------|-----------------------------------|
| 前馈（Guides）  | 硬规则门控（白名单、预算上限）        | 领域知识检索（Runbook、架构决策） |
| 反馈（Sensors） | 结构化校验（Schema 验证、SLA 计时器） | AI 评审模型（LLM-as-Judge 打分）  |

设计原则：确定性控制用于边界可知的场景，概率性控制仅用于需要判断的场景。

后端类比：Guides ≈ Pre-commit Hooks Checkstyle ArchUnit（编码前约束代码风格）；Sensors ≈ JaCoCo（覆盖率）+ SonarQube（代码质量）+ 集成测试套件（运行后验证）。后端工程师一直在用 Guides 和 Sensors，只是没这么叫——Pre-commit Hook 是 Guide，CI Pipeline 是 Sensor。

## 五、推理三明治策略

### 5.1 问题：推理计算预算的分配

推理模型（如 GPT-5.2-Codex）支持多个推理等级。GPT-5.2-Codex 有 4 个推理模式：low、medium、high、xhigh。xhigh 推理等级适合深度研究、异步工作流和需要长时间运行的 Agent 任务。

你可以对每个子任务都使用最高推理预算，但大部分工作并不需要"深度思考"——而且 xhigh 会消耗超过 2 倍的 token 和时间。

### 5.2 推理三明治：xhigh-high-xhigh

LangChain 在 Terminal Bench 2.0 的实验中发现了一个有效的推理预算分配策略——推理三明治（Reasoning Sandwich）：

*（原文此处为示意图，复制时未保留）*

- 规划阶段用 xhigh：理解复杂问题需要深度推理，好的计划能更快到达可工作的解决方案
- 执行阶段降到 high：代码实现不需要每次都"深度思考"，降档节省 token 和时间
- 验证阶段回到 xhigh：发现 bug 需要深度分析

### 5.3 实验数据

LangChain 的实验数据表明：

- 全程 xhigh：53.9%（因 Agent 超时导致得分低）
- 全程 high：63.6%
- xhigh-high-xhigh 三明治：66.5%（最终采用方案）

全程 xhigh 反而比全程 high 差——因为深度推理消耗太多时间，导致 Agent 在 Timeout 前来不及完成验证。推理三明治在规划和验证两个关键阶段投入深度推理，在执行阶段节省时间，实现了最优的"质量-时间"平衡。

后端类比：推理三明治 ≈ CI/CD Pipeline 中不同阶段的资源分配策略。就像一条发布流水线：Pre-merge 阶段运行全面安全扫描和架构合规检查（高资源投入），Build 阶段只做快速编译和打包（中等资源投入），Post-deploy 阶段再回到全量集成测试和性能压测（高资源投入）。核心思想一致：在需要深度的阶段投入更多计算资源，在不需要的阶段节省资源。两个维度都真正相似——"为什么需要它"（资源有限，需按阶段分配）和"它如何工作"（按阶段动态调整资源等级）。

## 六、反模式：自我验证偏差

### 6.1 问题：让 Agent 验证自己

让 Agent 验证自己的输出，它会倾向于"确认"而非"挑战"。这不是 prompt 写得不好，而是结构性的问题。

2025-2026 年的研究直接揭示了这一现象的机制：

"模型在生成代码时已经做出了承诺。它的上下文充满了产生这段代码的推理过程。当你让它审查这段代码时，它不会发现刚才引入的 off-by-one 错误——它已经'决定'了这段代码是对的。你得到的不是第二意见，而是第一意见的重新表述。"

这就是自我验证偏差（Self-Validation Bias）。Self-Correction Bench 的实验量化了这一现象：LLM 纠正自身错误的平均失败率为 64.5%，但能可靠地修复来自外部来源的相同错误。

### 6.2 根本原因：错误相关性

信息论分析给出了更深层的解释：当一个系统先生成假设、再自我评估时，自我评估的信息量取决于错误相关性。当评估者和生成者在相同输入上犯相同错误时，自我评估无法提供有用的信息——"一致"可能只意味着"犯了同样的错"。

### 6.3 解决方案：上下文隔离

解法不是"写更好的 prompt"，而是结构性的上下文隔离：

- 分离上下文窗口：验证 Agent 在全新的会话中运行，看不到生成 Agent 的推理过程
- 只传输出，不传推理：验证者只收到代码 diff 和原始需求，不收到生成者的解释
- 跨模型审查：用不同家族的模型做验证者（如 Claude 生成、GPT 审查），减少错误相关性

后端类比：自我验证偏差 ≈ "让写代码的人自己 Review 自己的 PR"。后端工程师都知道这是反模式——写代码时的假设会延续到 Review 中。解法一样：代码审查必须由不同的人（或不同的上下文）来做。两个维度都真正相似——"为什么需要它"（生成者的盲点会延续到审查中）和"它如何工作"（通过隔离审查者的上下文来打破错误相关性）。

## 七、Agent 互审机制

### 7.1 Builder-Validator 架构

基于上下文隔离的原则，生产级的 Agent 验证采用 Builder-Validator 双 Agent 架构：

*（原文此处为示意图，复制时未保留）*

关键设计约束：

- Validator 看不到 Builder 的推理——只接收代码 diff 和原始需求
- Validator 的角色是对抗性的——它的使命是"找出问题"，而非"确认正确"
- 使用不同模型家族——Builder 用 Claude，Validator 用 GPT，减少错误相关性
- 每次审查都用全新会话——避免上下文累积导致判断偏移

### 7.2 LangChain 的 RubricMiddleware

LangChain 在 2026 年 6 月发布了 RubricMiddleware，将 Agent 互审机制产品化。

工作流程：

- Agent 完成工作后，一个独立的 grader 子 Agent 对照 rubric（评分标准）审查输出
- 全部通过 → 运行结束
- 有未通过项 → grader 的逐条反馈注入回主 Agent 的对话，Agent 再次运行
- 循环直到 rubric 全部满足，或达到配置的迭代上限

关键设计：grader 是一个独立的子 Agent，可以调用工具（运行测试、Lint、验证输出）来收集证据，而不是凭空推理。

### 7.3 三 Agent 深度审查

对于高风险场景，可以扩展为三 Agent 架构：

- Architect Agent：审查架构设计、模块耦合、API 契约
- Security Agent：审查注入风险、认证问题、密钥暴露
- QA Agent：审查可测试性、遗漏的测试用例、边界条件

每个 Agent 在独立会话中审查同一份 diff，最后由聚合 Agent 合并结果。多个 Agent 的分歧往往是最有价值的信号——它标记了不确定的区域，值得人类重点关注。

后端类比：Agent 互审 ≈ 双人 Code Review（Pair Review）机制。Builder-Validator 对应"开发者提交→审查者审查"的标准 PR 流程。三 Agent 架构对应"前端审查+安全审查+QA 审查"的多角色审查流水线。核心原则一致：审查者与被审查者必须独立。

## 八、后端视角映射

| Agent 验证机制         | 后端对应概念                          | 共同原则                 |
|------------------------|---------------------------------------|--------------------------|
| Plan-Build-Verify-Fix  | TDD 的 Red-Green-Refactor             | 先定义正确性标准再实现   |
| 基于规则的验证         | CI/CD Pipeline（编译→单测→集成→Lint） | 确定性 pass/fail 判断    |
| 视觉反馈验证           | 视觉回归测试（Percy / Applitools）    | 截图对比检测视觉差异     |
| LLM-as-Judge           | SonarQube + 人工 Code Review          | 语义级质量评估           |
| Guides（前馈控制）     | Pre-commit Hooks Checkstyle ArchUnit  | 行动前约束               |
| Sensors（反馈控制）    | JaCoCo 覆盖率 + SonarQube + 集成测试  | 行动后验证               |
| 推理三明治             | CI/CD Pipeline 阶段资源分配           | 不同阶段不同资源分配     |
| 自我验证偏差           | 开发者自审自己的 PR                   | 审查者必须与被审查者独立 |
| Builder-Validator 架构 | 双人 Code Review / PR 审查流程        | 生成与验证分离           |
| RubricMiddleware       | 持续集成中的质量门禁（Quality Gate）  | 评分标准驱动的迭代       |
| 三 Agent 深度审查      | 多角色审查（前端+安全+QA）            | 多维度独立审查           |

核心洞察：后端工程师在 CI/CD、TDD、Code Review 上的经验可以直接迁移到 Agent 验证循环。唯一的新挑战是：传统系统中验证工具是给人用的（人看测试报告），Agent 系统中验证工具是给 Agent 用的（Agent 读测试输出自行修正）——验证信号从"人读"变成了"机读"，这要求验证输出必须是结构化的、可被 Agent 理解的格式。

## 九、代码实战：Plan-Build-Verify-Fix 闭环

下面实现一个完整的验证循环，包含规划、构建、验证（规则验证 + LLM-as-Judge）、修复四个阶段：

```python
"""
Plan-Build-Verify-Fix 验证闭环
涵盖：规划、构建、基于规则的验证（运行测试）、LLM-as-Judge 验证、修复
"""

from enum import Enum
from dataclasses import dataclass


# ==================== 状态定义 ====================

class VerifyStatus(Enum):
    """验证结果状态"""
    PASSED = "passed"
    FAILED = "failed"
    NEEDS_FIX = "needs_fix"


@dataclass
class VerifyResult:
    """验证结果"""
    status: VerifyStatus
    message: str
    failed_items: list[str]


# ==================== 基于规则的验证器 ====================

class RuleVerifier:
    """
    基于规则的验证：运行测试套件
    对标 CI/CD Pipeline 中的测试阶段
    """

    def __init__(self):
        # 模拟测试套件：每个测试名 -> 是否通过
        self.tests = {
            "test_register_valid_user": True,
            "test_register_duplicate_email": False,   # 故意失败
            "test_register_invalid_email": True,
            "test_register_missing_password": False,   # 故意失败
        }

    def run_tests(self) -> VerifyResult:
        """运行全部测试，返回验证结果"""
        failed = [name for name, passed in self.tests.items() if not passed]
        if failed:
            return VerifyResult(
                status=VerifyStatus.FAILED,
                message=f"测试失败: {len(failed)} 个测试未通过",
                failed_items=failed,
            )
        return VerifyResult(
            status=VerifyStatus.PASSED,
            message="全部测试通过",
            failed_items=[],
        )

    def fix_test(self, test_name: str):
        """修复某个测试（模拟 Agent 修复 bug 的行为）"""
        if test_name in self.tests:
            self.tests[test_name] = True


# ==================== LLM-as-Judge 验证器 ====================

class LLMJudge:
    """
    LLM-as-Judge 验证：独立评审 Agent 评估输出质量
    对标自动化 Code Review
    """

    def __init__(self):
        # 模拟评分标准（rubric）
        self.rubric = {
            "错误处理": False,    # 故意不通过
            "输入校验完整性": True,
            "API 响应格式": True,
            "安全防护": False,    # 故意不通过
        }

    def evaluate(self, code: str) -> VerifyResult:
        """对照 rubric 评估代码质量"""
        failed = [item for item, passed in self.rubric.items() if not passed]
        if failed:
            return VerifyResult(
                status=VerifyStatus.NEEDS_FIX,
                message=f"评审未通过: {len(failed)} 项不达标",
                failed_items=failed,
            )
        return VerifyResult(
            status=VerifyStatus.PASSED,
            message="评审全部通过",
            failed_items=[],
        )

    def fix_rubric_item(self, item: str):
        """修复某个评审项（模拟 Agent 根据反馈改进）"""
        if item in self.rubric:
            self.rubric[item] = True


# ==================== Plan-Build-Verify-Fix 闭环 ====================

class VerificationLoop:
    """
    Plan-Build-Verify-Fix 验证闭环
    串联规划、构建、规则验证、LLM 评审、修复
    """

    def __init__(self, max_iterations: int = 5):
        self.rule_verifier = RuleVerifier()
        self.llm_judge = LLMJudge()
        self.max_iterations = max_iterations
        self.iteration_log: list[str] = []

    def plan(self, task_spec: str) -> str:
        """Planning & Discovery：读取任务，建立计划"""
        plan = f"计划: 实现 '{task_spec}'，包含路由、模型、校验、测试"
        self.iteration_log.append(f"[Planning] {plan}")
        print(f"  [Planning] ✅ 计划已建立: {plan}")
        return plan

    def build(self, plan: str) -> str:
        """Build：按计划实现代码"""
        code = f"根据计划生成的代码: {plan}"
        self.iteration_log.append(f"[Build] 代码已生成")
        print(f"  [Build] ✅ 代码已生成")
        return code

    def verify(self, code: str) -> VerifyResult:
        """
        Verify：双层验证
        第一层：基于规则的验证（运行测试）
        第二层：LLM-as-Judge（语义评审）
        """
        # 第一层：规则验证
        print(f"  [Verify] 运行规则验证（测试套件）...")
        rule_result = self.rule_verifier.run_tests()
        if rule_result.status == VerifyStatus.FAILED:
            self.iteration_log.append(
                f"[Verify] 规则验证失败: {rule_result.failed_items}"
            )
            print(f"  [Verify] ❌ 规则验证失败: {rule_result.failed_items}")
            return rule_result

        print(f"  [Verify] ✅ 规则验证通过")

        # 第二层：LLM 评审（规则通过后才进行）
        print(f"  [Verify] 运行 LLM-as-Judge 评审...")
        judge_result = self.llm_judge.evaluate(code)
        if judge_result.status == VerifyStatus.NEEDS_FIX:
            self.iteration_log.append(
                f"[Verify] LLM 评审未通过: {judge_result.failed_items}"
            )
            print(f"  [Verify] ❌ 评审未通过: {judge_result.failed_items}")
            return judge_result

        print(f"  [Verify] ✅ LLM 评审通过")
        return judge_result

    def fix(self, result: VerifyResult) -> str:
        """Fix：根据验证结果修复问题"""
        print(f"  [Fix] 分析失败原因: {result.failed_items}")
        for item in result.failed_items:
            # 判断是测试失败还是评审不通过
            if item.startswith("test_"):
                self.rule_verifier.fix_test(item)
                print(f"  [Fix] 🔧 修复测试: {item}")
            else:
                self.llm_judge.fix_rubric_item(item)
                print(f"  [Fix] 🔧 改进评审项: {item}")
        self.iteration_log.append(f"[Fix] 已修复: {result.failed_items}")
        return f"修复了 {len(result.failed_items)} 个问题"

    def run(self, task_spec: str) -> bool:
        """
        执行完整的 Plan-Build-Verify-Fix 闭环
        流程：Planning → Build → (Verify → Fix) 循环
        Build 只执行一次，Verify-Fix 循环迭代直到通过或达到上限
        """
        print("=" * 60)
        print(f"启动验证闭环: {task_spec}")
        print("=" * 60)

        # Planning（执行一次）
        plan = self.plan(task_spec)

        # Build（执行一次）
        code = self.build(plan)

        # Verify-Fix 循环
        for i in range(self.max_iterations):
            print(f"\n--- 第 {i+1} 轮验证 ---")

            # Verify
            result = self.verify(code)

            # 判断是否通过
            if result.status == VerifyStatus.PASSED:
                print(f"\n✅ 验证闭环通过！共迭代 {i+1} 轮")
                return True

            # Fix
            self.fix(result)

        print(f"\n❌ 达到最大迭代次数 ({self.max_iterations})，仍未通过")
        return False


# ==================== 运行演示 ====================

if __name__ == "__main__":
    loop = VerificationLoop(max_iterations=5)

    # 执行验证闭环
    success = loop.run("实现用户注册 REST API")

    # 输出迭代日志
    print("\n" + "=" * 60)
    print("迭代日志")
    print("=" * 60)
    for log in loop.iteration_log:
        print(f"  - {log}")
```

### 代码设计要点

- 双层验证：先跑规则验证（确定性），规则通过后再跑 LLM 评审（概率性）——符合"确定性控制优先"原则
- 闭环可失败：verify() 返回 FAILED 或 NEEDS_FIX 时，自动回到 fix() 修复后重新验证
- 迭代上限：max_iterations=5 防止无限循环，对应 Stripe 的"最多 2 轮"理念（本文放宽到 5 轮以适配更复杂场景）
- 修复后全量验证：每次 fix() 后 verify() 重新运行全部测试，防止修复引入回归
- Build 只执行一次：Planning 和 Build 各执行一次，Verify-Fix 循环迭代——与 Mermaid 流程图一致，代码修改后通过 Verify-Fix 循环迭代修复，而非每次重新生成代码
- 结构化输出：VerifyResult 包含 failed_items 列表，Agent 可以精确定位问题——验证信号是"机读"的
- 运行输出预览

执行上述代码，预期输出如下：

```text
============================================================
启动验证闭环: 实现用户注册 REST API
============================================================
  [Planning] ✅ 计划已建立: 计划: 实现 '实现用户注册 REST API'，包含路由、模型、校验、测试
  [Build] ✅ 代码已生成

--- 第 1 轮验证 ---
  [Verify] 运行规则验证（测试套件）...
  [Verify] ❌ 规则验证失败: ['test_register_duplicate_email', 'test_register_missing_password']
  [Fix] 分析失败原因: ['test_register_duplicate_email', 'test_register_missing_password']
  [Fix] 🔧 修复测试: test_register_duplicate_email
  [Fix] 🔧 修复测试: test_register_missing_password

--- 第 2 轮验证 ---
  [Verify] 运行规则验证（测试套件）...
  [Verify] ✅ 规则验证通过
  [Verify] 运行 LLM-as-Judge 评审...
  [Verify] ❌ 评审未通过: ['错误处理', '安全防护']
  [Fix] 分析失败原因: ['错误处理', '安全防护']
  [Fix] 🔧 改进评审项: 错误处理
  [Fix] 🔧 改进评审项: 安全防护

--- 第 3 轮验证 ---
  [Verify] 运行规则验证（测试套件）...
  [Verify] ✅ 规则验证通过
  [Verify] 运行 LLM-as-Judge 评审...
  [Verify] ✅ LLM 评审通过

✅ 验证闭环通过！共迭代 3 轮
运行轨迹说明：

第 1 轮：规则验证发现 2 个测试失败 → Fix 修复测试

第 2 轮：规则验证通过，LLM 评审发现 2 项不达标 → Fix 改进代码质量

第 3 轮：双层验证全部通过 → 闭环结束
```

这验证了文章描述的"先规则验证、后 LLM 评审"的双层验证逻辑，以及"Build 一次、Verify-Fix 循环迭代"的闭环结构。

后端类比：这段代码的架构 ≈ CI/CD Pipeline + Quality Gate。RuleVerifier 是 CI 中的测试阶段（确定性 pass/fail），LLMJudge 是 SonarQube 的 Quality Gate（语义级评分）。VerificationLoop 是 Pipeline 编排器，串联 Build→Verify→Fix 的循环。VerifyResult.failed_items ≈ CI 中的结构化测试报告——不是给人看的文本，而是给下游系统（Agent）消费的结构化数据。

## 十、总结与下篇预告

### 本文核心要点

验证循环是"让 Agent 不偷工减料"的系统工程。我们通过七个层次建立了完整的认知闭环：

```text
问题定义 → Agent 天生"写完就停"，验证不是自然行为
    ↓
强制闭环 → Plan-Build-Verify-Fix（对照任务规格，不是对照自己的代码）
    ↓
三种验证 → 基于规则（确定性） / 视觉反馈（半确定） / LLM-as-Judge（概率性）
    ↓
控制框架 → Guides（前馈）+ Sensors（反馈），必须配对设计
    ↓
资源策略 → 推理三明治 xhigh-high-xhigh（规划深、执行快、验证深）
    ↓
反模式 → 自我验证偏差（64.5% 失败率），解法是上下文隔离
    ↓
互审机制 → Builder-Validator 架构 + RubricMiddleware + 三 Agent 深度审查
    ↓
后端映射 → TDD + CI/CD + Code Review + Quality Gate
    ↓
代码落地 → Plan-Build-Verify-Fix 闭环（双层验证 + 迭代修复）
```

一句话总结：Agent 验证循环的本质是"把 TDD 和 CI/CD 自动化后强加给 Agent"——不是问 Agent "你做完了吗"，而是用确定性的测试和独立的评审 Agent 来回答"你做得对吗"。后端工程师在 CI/CD、TDD、Code Review 上的经验可以直接迁移，唯一的新挑战是验证信号从"人读"变成了"机读"——验证输出必须是结构化的，才能被 Agent 消费并驱动自我修复。
