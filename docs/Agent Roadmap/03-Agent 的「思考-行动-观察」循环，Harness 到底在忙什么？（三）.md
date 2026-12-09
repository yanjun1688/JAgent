# Agent 的「思考-行动-观察」循环，Harness 到底在忙什么？（三）

## 一、场景切入：查天气并推荐穿搭

先别急着讲概念，我们从一个你能直接看懂的任务开始。

用户问：

「我明天要去上海出差，帮我查一下天气，再推荐一套穿搭。」

如果是传统 REST 接口，后端会把这句话丢给 N 个硬编码步骤：

- 正则匹配城市 = 上海
- 正则匹配日期 = 明天
- 调用天气 API
- 拿到温度后，按 if-else 推荐衣服
- 拼接返回

这套逻辑能跑，但脆弱：用户说「下周三去杭州开会穿什么」，你的正则可能就跪了。

Agent 的做法完全不同。它不会把所有步骤写死，而是让模型自己决定下一步。内部发生的事情大概是这样：

```text
用户：明天去上海出差，查天气并推荐穿搭。

[Think 1]
→ 用户需要两个信息：上海明天的天气，以及基于天气的穿搭建议。
→ 我有 get_weather 工具，先调用它。

[Action 1] 调用 get_weather(city="上海", date="明天")

[Observe 1]
→ 天气 API 返回：上海明天 18~24℃，多云，有微风。

[Think 2]
→ 温度适中，多云，不需要厚外套，但也不能穿短袖。
→ 我有 recommend_clothing 工具，把天气传给它。

[Action 2] 调用 recommend_clothing(temperature="22℃", weather="多云", wind="微风")

[Observe 2]
→ 穿搭建议返回：薄针织开衫 + 九分裤 + 休闲鞋。

[Think 3]
→ 已经拿到天气和穿搭，可以直接回答用户，不需要再调用工具。

[Final] 上海明天 18~24℃ 多云有微风，建议穿薄针织开衫 + 九分裤 + 休闲鞋。
```

注意这里的关键：下一步行动不是由 if-else 决定，而是由模型每次推理后动态决定。这就是 Agent 循环的核心。

Harness 在这里做了什么？它负责：

- 把用户的 query 和工具描述组织成 Prompt；
- 调用 LLM；
- 解析 LLM 输出，判断它是「直接回答」还是「要调用工具」；
- 执行工具，捕获结果；
- 把结果塞回上下文，再次调用 LLM；
- 判断什么时候该终止循环，把答案抛给用户。

如果把这个过程画成图，就是这样：

```text
用户输入
   │
   ▼
[Prompt 组装] ────────────────────┐
   │                              │
   ▼                              │
[LLM 推理] → 输出 Thought/Action  │
   │                              │
   ▼                              │
[输出分类] 工具调用？还是答案？      │
   │                              │
   ├─ 是工具调用 → [工具执行]       │
   │       │                      │
   │       ▼                      │
   │   [Observation]              │
   │       │                      │
   └───────┴──────────────────────┘
           │
           ▼
      循环继续 or 终止
```

## 二、ReAct 范式解析：不是循环，是「循环里有决策」

ReAct 这个词来自 Google 2022 年的论文 ReAct: Synergizing Reasoning and Acting in Language Models。它把推理（Reasoning）和行动（Acting）交织在一起：模型先想，再动，再观察，再想，再动……

### 2.1 Thought → Action → Observation 的闭环

```text
Thought  ──►  Action  ──►  Observation
   ▲                        │
   └────────────────────────┘
```

- Thought：模型对当前处境的理解，以及下一步该做什么的推理。
- Action：基于 Thought 产生的具体动作，通常是一个工具调用。

Observation：工具执行后的结果，回传给模型作为下一轮 Thought 的输入。

闭环不断旋转，直到 Thought 认为「任务已完成」或达到最大步数。

### 2.2 与传统编程循环的本质区别

传统循环里，循环体是固定的：

```text
for city in cities:
    weather = get_weather(city)
    print(weather)
```

每一步该调用什么函数、传什么参数，程序员在写代码时就定死了。

Agent 循环里，循环体是动态生成的：每一轮由 LLM 根据当前上下文，自己决定「接下来要调用哪个工具、传什么参数、还是直接给答案」。

这就好比：

传统程序是火车轨道，车只能按轨道走；

Agent 是自动驾驶汽车，每次看到路况后自己决定左转、右转还是直行。

### 2.3 用 Spring Interceptor 链类比

如果你熟悉 Spring 的 HandlerInterceptor，会很容易理解。

Spring 的拦截器链：

```text
请求 → Interceptor1.preHandle() → Interceptor2.preHandle() → Controller
                                          │
                              返回 false 则中断流程
```

Agent 的循环也有点像：

```text
用户输入 → 组装 Prompt → LLM 推理 → 输出分类 → 工具执行 → 结果回环
                                                  │
                                    模型决定继续还是终止
区别是：

Spring 的拦截器逻辑是硬编码的；
```

Agent 的「拦截/继续」决策是模型动态生成的。

这也解释了为什么 Harness 不能太重：如果 Harness 把太多决策逻辑写死，就退化成传统拦截器链，失去了 Agent 的灵活性。

## 三、七步编排循环：从 Prompt 到终止判断

下面我们拆解一个工业级 Agent 的七步循环。每一步都给出伪代码和关键注意点。

### Step 1：Prompt 组装

```python
def build_prompt(system_prompt, tools, memory, history, query):
    messages = []
    messages.append({"role": "system", "content": system_prompt})

    # 把工具 schema 塞进 system prompt，让模型知道能调用什么
    tool_descriptions = format_tools(tools)  # JSON Schema / OpenAI function schema
    messages.append({"role": "system", "content": tool_descriptions})

    # 记忆：长期 facts、用户偏好
    for mem in memory:
        messages.append({"role": "system", "content": f"[记忆] {mem}"})

    # 历史对话
    messages.extend(history)

    # 当前用户输入
    messages.append({"role": "user", "content": query})
    return messages
```

后端映射：这就像 Spring 的 Filter 在请求到达 Controller 之前，把 security context、traceId、tenantId 都封装到 ThreadLocal 里。

### Step 2：LLM 推理

```python
def llm_infer(messages, model="gpt-4o"):
    response = openai.chat.completions.create(
        model=model,
        messages=messages,
        tools=tools,
        stream=True
    )
    return stream_to_full_text(response)
```

注意点：流式响应需要处理 delta 片段，最后聚合成完整消息。如果是本地小模型，可能还要做 token 限制和超时保护。

后端映射：相当于调用一个远程 Service。要有重试、超时、熔断、降级，不能裸调。

### Step 3：输出分类

LLM 返回后，必须解析它到底想干什么。通常有三种情况：

| 类型       | 判定方式                  | 处理动作                      |
|------------|---------------------------|-------------------------------|
| 纯文本答案 | 没有 tool_calls           | 直接返回给用户，循环终止      |
| 工具调用   | 包含 tool_calls 字段      | 解析函数名和参数，进入 Step 4 |
| Handoff    | 包含 handoff / 特殊 token | 把对话转给另一个 Agent 处理   |

```python
def classify_output(llm_output):
    if llm_output.get("tool_calls"):
        return "tool_call", llm_output["tool_calls"]
    if llm_output.get("handoff"):
        return "handoff", llm_output["handoff"]
    return "answer", llm_output["content"]
```

### Step 4：工具执行

工具执行是 Agent 循环里最危险的一步，必须严谨。

```python
def execute_tool(tool_name, arguments, tool_registry):
    tool = tool_registry.get(tool_name)
    if not tool:
        return f"错误：未找到工具 {tool_name}"

    # 参数校验：JSON Schema 校验
    validate(arguments, tool.schema)

    # 权限检查：该工具是否允许当前用户/会话调用
    if not permission_check(tool, context):
        return f"错误：没有权限调用 {tool_name}"

    # 沙箱执行，捕获所有异常
    try:
        result = tool.run(**arguments)
        return result
    except Exception as e:
        logger.error(f"工具 {tool_name} 执行失败", exc_info=True)
        return f"工具执行失败：{type(e).__name__}: {str(e)}"
```

后端映射：工具调用 ≈ Service 层方法调用。参数校验像 JSR-303，权限检查像 Spring Security，异常处理像全局 @ControllerAdvice。

### Step 5：结果打包

工具返回的结果五花八门：JSON、字符串、图片 URL、错误信息。必须统一格式化成 LLM 能读懂的 ToolMessage。

```python
def pack_observation(tool_call_id, tool_name, result):
    return {
        "role": "tool",
        "tool_call_id": tool_call_id,
        "name": tool_name,
        "content": json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result
    }
```

注意：如果结果很长，还要做截断或摘要，否则上下文会爆。

### Step 6：上下文更新

把 Observation 追加到历史消息里，为下一轮 LLM 推理做准备。

```text
history.append(llm_output)
history.append(observation)

# 上下文压缩：超过阈值时触发摘要或截断
if token_count(history) > MAX_CONTEXT_TOKENS:
    history = compress_history(history)
```

后端映射：这像 ThreadLocal 的上下文传递，或者像微服务链路中的 trace 上下文。每个 Agent 步骤都在同一个「请求上下文」里读写。

### Step 7：循环继续 or 终止判断

```text
while True:
    if step_count > MAX_STEPS:
        return "达到最大步数，终止循环"

    messages = build_prompt(system, tools, memory, history, query)
    llm_output = llm_infer(messages)
    category, payload = classify_output(llm_output)

    if category == "answer":
        return payload

    if category == "tool_call":
        for tool_call in payload:
            result = execute_tool(tool_call["name"], tool_call["arguments"])
            observation = pack_observation(tool_call["id"], tool_call["name"], result)
            history.append(llm_output)
            history.append(observation)
        continue

    if category == "handoff":
        return handoff_to_agent(payload, history)
```

终止条件通常有：

- 模型输出最终答案（没有工具调用）；
- 达到最大循环步数（防止死循环）；
- 工具连续失败多次；
- 用户主动中断；
- Handoff 到其他 Agent。

## 四、Dumb Loop vs Thick Harness：哲学辩论

Agent 循环到底应该多「笨」？Harness 应该多「厚」？这个行业里有两派观点。

### 4.1 Anthropic 立场：Harness 越薄越好，智能在模型

Anthropic 在 Building effective agents（2024）里明确提出：Agent 的智能应该来自模型，而不是来自复杂的框架控制流。

他们认为：

- 过多的状态机、分支、Retry 逻辑会掩盖模型的推理能力；
- 复杂的 Harness 容易变成「硬编码的智能」，难以维护；
- 薄 Harness + 强模型 = 更通用、更灵活的系统。

简单理解：Harness 只要做好 Prompt 组装、工具执行、上下文更新三件事，剩下的交给模型。

### 4.2 LangGraph 立场：显式控制才能可靠

LangGraph 的思路是：把 Agent 的每一步都变成图里的节点和边。

- 每个节点是一个 Agent 或工具；
- 每条边是明确的条件跳转；
- 你可以看日志、打断点、重放。

这种「 Thick Harness 」适合：

- 多 Agent 协作系统；
- 需要严格审计的金融、医疗场景；
- 长期运行、可能跨会话的任务。

### 4.3 我的判断：不同场景不同选择

| 场景                             | 推荐模式          | 原因                                |
|----------------------------------|-------------------|-------------------------------------|
| 单轮工具调用（查天气、算公式）   | Dumb Loop         | 简单、可控、易调试                  |
| 多 Agent 协作（客服、运维排障）  | Thick Harness     | 需要状态机、路由、审计              |
| 长周期任务（代码生成、数据处理） | Ralph Loop + 门控 | 跨会话、可恢复、有背压              |
| 高并发服务接口                   | 不要当 Agent 用   | Agent 循环 latency 高，不适合高并发 |

一句话总结：模型越强，Harness 可以越薄；流程越关键、越复杂，Harness 越要厚。

## 五、Ralph Loop 模式：跨会话的连续性

Ralph Loop 是 Claude Code 团队早期提出的一种模式，名字来自 Ralph，核心思想是：把 Agent 变成一个可以跨会话持续运行的循环。

### 5.1 为什么需要跨会话记忆

很多任务不是一次对话能完成的。比如：

- 生成一个完整项目的代码，需要几十轮工具调用；
- 数据分析任务要跑多个 SQL、画图、写报告；
- 运维排障要在多个系统里查日志、执行命令。

如果每次重启会话都清空上下文，前面的推理就白费了。Ralph Loop 解决的就是「会话重启后的连续性」问题。

### 5.2 两阶段架构：Initializer Agent + Coding Agent

```text
[Initializer Agent]
   │
   ├── 读取 PROMPT.md / 任务描述
   ├── 检查环境、拉仓库、读历史状态
   └── 生成一份「当前任务上下文」
           │
           ▼
   [Coding Agent]  ← 持续运行，循环执行
           │
           ├── 读上下文
           ├── LLM 推理
           ├── 工具执行
           ├── 更新状态文件
           └── 决定继续还是终止
```

Initializer Agent 负责「开局」，Coding Agent 负责「持久战」。

### 5.3 核心实现：一个 while true 循环

```bash
#!/bin/bash
# run_agent.sh

while true; do
    cat PROMPT.md | claude-code --continue
    # 如果上一次失败或没完成，循环会继续
    # 通过退出码或状态文件判断何时停止
    if [[ -f STOP_FLAG ]]; then
        break
    fi
done
```

这个 shell 循环看起来简陋，但威力在于：它让 Agent 可以跨会话「接力跑」。每次 claude-code --continue 都会从上一次状态恢复，继续执行未完成的任务。

### 5.4 背压门控：测试/Lint 不通过时不推进

Ralph Loop 最关键的不是循环，而是门控。它不是无条件继续，而是根据检查结果决定是否推进：

```text
while True:
    # 执行一轮 Agent
    agent.run_step()

    # 背压门控：检查测试、Lint、类型
    if not run_tests():
        logger.error("测试未通过，停止推进，等待修复")
        break

    if not run_lint():
        logger.error("Lint 未通过，停止推进")
        break

    # 状态文件判断任务是否完成
    if task_finished():
        break
```

后端映射：这就像一个带状态的 Cron Job + 条件门控。Cron Job 负责定时拉起，条件门控决定是否进入下一步。失败的步骤不会继续，而是等待人工或 Agent 自我修复。

## 六、后端视角映射：把抽象概念落地

把 Agent 循环映射到后端熟悉的概念，有助于设计自己的 Agent 系统。

| Agent 概念  | 后端映射                   | 备注                                            |
|-------------|----------------------------|-------------------------------------------------|
| Prompt 组装 | Servlet Filter Chain       | 每层 Filter 加料：安全上下文、工具 schema、记忆 |
| LLM 推理    | 远程 RPC 调用              | 需要超时、重试、熔断、流式处理                  |
| 输出分类    | 消息路由/分发器            | 根据消息类型分发到不同处理器                    |
| 工具执行    | Service 层方法 + AOP 拦截  | 参数校验、权限检查、异常捕获、日志记录          |
| 结果打包    | 统一响应体封装             | 把工具结果格式化为 LLM 可读的 ToolMessage       |
| 上下文更新  | ThreadLocal 上下文传递     | 每一步在同一个请求上下文里读写                  |
| 循环终止    | 状态机终态判断             | 达到终态、最大步数、失败次数、用户中断          |
| Ralph Loop  | 带状态 Cron Job + 条件门控 | 跨会话运行，失败时停止推进                      |

这个映射不是生搬硬套。它提醒我们：Agent 系统虽然新，但底层的工程问题——并发、超时、异常、状态、上下文、可观测性——和后端系统一模一样。

## 七、代码实战：最小化 Agent Loop（Python）

下面是一个能直接跑通的 100 行左右 Python 示例。它模拟了一个 LLM，支持「思考 → 调用工具 → 观察 → 继续或终止」的完整循环。

```python
import json
import re

# ======================== 工具注册表 ========================

def get_weather(city: str, date: str = "今天") -> str:
    """模拟天气查询工具"""
    return f"{city}{date}天气：18~24℃，多云，微风。"


def recommend_clothing(temperature: str, weather: str, wind: str) -> str:
    """模拟穿搭推荐工具"""
    return f"根据{temperature}、{weather}、{wind}，推荐：薄针织开衫 + 九分裤 + 休闲鞋。"


TOOL_REGISTRY = {
    "get_weather": get_weather,
    "recommend_clothing": recommend_clothing,
}


# ======================== 工具 schema 描述 ========================

TOOLS_SCHEMA = """
可用工具：
1. get_weather(city: str, date: str = "今天") -> 返回城市天气
2. recommend_clothing(temperature: str, weather: str, wind: str) -> 返回穿搭建议

请按以下格式输出你的决策：
- 如果需要调用工具：THINK: 你的推理过程。ACTION: 工具名。参数：{"key": "value"}
- 如果可以直接回答：THINK: 你的推理过程。ANSWER: 最终答案
"""


# ======================== 模拟 LLM 推理 ========================

def mock_llm(messages, history_len):
    """用一个简单的规则模拟 LLM 的推理和工具调用。
    真实系统这里应调用 OpenAI/Claude/本地模型 API。
    """
    last_user = None
    for m in reversed(messages):
        if m["role"] == "user":
            last_user = m["content"]
            break

    # 第一轮：没有天气信息，调用 get_weather
    if history_len == 0:
        return {
            "think": "用户需要天气和穿搭。我应先查天气。",
            "action": "get_weather",
            "arguments": {"city": "上海", "date": "明天"},
        }

    # 第二轮：已有天气信息，调用 recommend_clothing
    if history_len == 2:
        return {
            "think": "已拿到天气信息，现在调用穿搭推荐工具。",
            "action": "recommend_clothing",
            "arguments": {
                "temperature": "22℃",
                "weather": "多云",
                "wind": "微风",
            },
        }

    # 第三轮：直接回答
    return {
        "think": "已拿到天气和穿搭，可以给出最终答案。",
        "answer": "上海明天 18~24℃ 多云有微风，建议穿薄针织开衫 + 九分裤 + 休闲鞋。",
    }


# ======================== Prompt 组装 ========================

def build_prompt(system_prompt, tools_schema, history, query):
    """把系统提示、工具 schema、历史对话、用户输入组装成消息列表。"""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "system", "content": tools_schema},
    ]
    messages.extend(history)
    messages.append({"role": "user", "content": query})
    return messages


# ======================== 输出解析 ========================

def parse_llm_output(output):
    """解析模拟 LLM 的输出，判断是工具调用还是最终答案。"""
    if "answer" in output:
        return "answer", output.get("answer")
    if "action" in output:
        return "tool_call", output
    return "unknown", None


# ======================== 工具执行 ========================

def execute_tool(action, arguments):
    """执行工具调用，用 try-catch 包裹，返回 Observation。"""
    tool = TOOL_REGISTRY.get(action)
    if not tool:
        return f"错误：未找到工具 {action}"
    try:
        return tool(**arguments)
    except Exception as e:
        return f"工具执行失败：{type(e).__name__}: {e}"


# ======================== Agent 主循环 ========================

def agent_loop(query, max_steps=5):
    """Agent 的 Think-Action-Observe 循环。"""
    system_prompt = "你是一个 helpful 的助手，会根据用户需求调用工具。"
    history = []

    for step in range(max_steps):
        print(f"\n=== Step {step + 1} ===")

        # Step 1: 组装 Prompt
        messages = build_prompt(system_prompt, TOOLS_SCHEMA, history, query)

        # Step 2: LLM 推理
        llm_output = mock_llm(messages, len(history))
        print(f"THINK: {llm_output.get('think', '')}")

        # Step 3: 输出分类
        category, payload = parse_llm_output(llm_output)

        if category == "answer":
            # 终止循环
            print(f"ANSWER: {payload}")
            return payload

        if category == "tool_call":
            action = payload["action"]
            arguments = payload["arguments"]
            print(f"ACTION: {action}({arguments})")

            # Step 4: 工具执行
            observation = execute_tool(action, arguments)
            print(f"OBSERVATION: {observation}")

            # Step 5 & 6: 结果打包并更新上下文
            history.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            history.append({"role": "tool", "content": observation})

        else:
            print("未知输出类型，终止循环")
            return None

    print("达到最大步数，终止循环")
    return None


# ======================== 运行 ========================

if __name__ == "__main__":
    result = agent_loop("我明天要去上海出差，帮我查一下天气，再推荐一套穿搭。")
    print(f"\n最终结果: {result}")
运行结果：
```

```text
=== Step 1 ===
```

THINK: 用户需要天气和穿搭。我应先查天气。

ACTION: get_weather({'city': '上海', 'date': '明天'})

OBSERVATION: 上海明天天气：18~24℃，多云，微风。

=== Step 2 ===

THINK: 已拿到天气信息，现在调用穿搭推荐工具。

ACTION: recommend_clothing({'temperature': '22℃', 'weather': '多云', 'wind': '微风'})

OBSERVATION: 根据22℃、多云、微风，推荐：薄针织开衫 + 九分裤 + 休闲鞋。

=== Step 3 ===

THINK: 已拿到天气和穿搭，可以给出最终答案。

ANSWER: 上海明天 18~24℃ 多云有微风，建议穿薄针织开衫 + 九分裤 + 休闲鞋。

最终结果: 上海明天 18~24℃ 多云有微风，建议穿薄针织开衫 + 九分裤 + 休闲鞋。

这个例子虽然用了一个 mock LLM，但骨架是真实的：Prompt 组装、工具执行、上下文更新、循环终止，一个都不少。把 mock_llm 替换成真正的 OpenAI/Claude API 调用，就是一个生产可用的最小 Agent。

## 八、总结：Harness 不是「壳」，是「循环的导演」

回到文章开头的问题：Harness 在循环中扮演什么角色？

它不是简单的包装壳，而是整个循环的导演：

- 组织舞台：把 Prompt、工具、记忆、历史拼装成模型能理解的输入；
- 调度演员：让 LLM 上场推理，然后按输出把任务分发给工具；
- 实时反馈：把工具结果回收、格式化，再送回给模型；
- 控制节奏：决定什么时候继续、什么时候终止、什么时候 handoff；
- 兜底保障：参数校验、权限检查、异常捕获、最大步数限制。

优秀的 Harness 既不能让模型觉得束手束脚（Dumb Loop 的价值），也不能完全放任自流（ Thick Harness 的必要性）。

理解了这一点，你就不会再把 Agent 看作「一个会调 API 的大模型」，而是会把它看作一个由模型驱动的、带状态反馈的循环控制系统。
