# agent harness系列（四）：工具系统设计-从 Function Calling 到 MCP 协议

Agent 如何「用手做事」？工具定义、沙箱、权限模型如何设计？

目标读者：有 3 年以上经验的后端开发者，熟悉 Java/Go/Python，了解中间件与分布式系统。本篇延续系列的「后端视角」特色——每个 AI 概念都用后端工程师熟悉的类比来解释。

## 场景切入：40 个工具 vs 15 个工具

Claude Code 内置了约 40 个工具，涵盖文件读写、代码搜索、命令执行、Git 操作等。但 Stripe 的 Minions 系统在单个工作流中只向 Agent 开放 15 个工具。不是 Stripe 做不出更多工具，而是他们发现了一个反直觉的事实：工具不是越多越好，过多的工具会让 Agent 的选择困惑率显著上升。

这引出了本文要回答的核心问题：Agent 如何「用手做事」？工具定义、沙箱隔离、权限模型、协议标准——这些在后端工程中司空见惯的概念，在 Agent 系统中如何重新设计？

如果你设计过微服务 API 网关，配置过 RBAC 权限，或者写过 Dockerfile，那么你已经掌握了构建 Agent 工具系统所需的 80% 技能。剩下的 20%，是 AI 场景下特有的约束和模式。

## 工具定义三要素

在后端工程中，一个 REST API 的设计需要关注路径、请求体、响应格式。Agent 的工具定义也遵循类似逻辑，但有三项核心要素——name、description 和 parameters。

### name：让模型和人类都能读懂

工具命名的最佳实践是 动词_名词 结构，例如 search_code、run_tests、read_file。这种命名方式有两个好处：一是模型在生成工具调用时更容易匹配意图，二是人类阅读 Agent 的推理轨迹时一目了然。

避免使用模糊的名称如 do_stuff 或 process。后端的类比是：你不会给一个微服务接口命名为 /api/handle，而是 /api/orders/create。

### description：模型选择工具的唯一依据

这是最关键也最容易被忽视的一点。description 是模型决定「用哪个工具」的唯一信息来源。模型看不到工具的实现代码，它只能依赖 description 来判断工具的功能边界。

#### 好的 description vs 差的 description

- 差的示例：search: "搜索代码" —— 太笼统，模型不知道具体搜索什么、返回什么格式。
- 好的示例：search_code: "在代码库中搜索匹配给定正则表达式的代码片段。支持按文件类型过滤（如 .py, .java）。返回匹配的代码行及其所在文件路径和行号。如果未找到匹配，返回空列表并明确告知用户。"

写好 description 的原则与写好 OpenAPI 文档的 summary 和 description 字段如出一辙：明确输入约束、输出格式、边界行为和失败时的表现。

### parameters：JSON Schema 作为「接口契约」

工具参数使用 JSON Schema 定义，包括字段类型、是否必填、取值范围、枚举值等。这与后端工程师熟悉的 OpenAPI/Swagger 规范几乎是一一对应的。

```json
{
  "name": "search_code",
  "description": "在代码库中搜索匹配给定正则表达式的代码片段...",
  "parameters": {
    "type": "object",
    "properties": {
      "pattern": {
        "type": "string",
        "description": "要搜索的正则表达式模式"
      },
      "file_extension": {
        "type": "string",
        "description": "按文件扩展名过滤，例如 .py 或 .java",
        "enum": [".py", ".java", ".go", ".js", ".ts"]
      },
      "max_results": {
        "type": "integer",
        "description": "最多返回的匹配数量",
        "default": 10,
        "minimum": 1,
        "maximum": 100
      }
    },
    "required": ["pattern"]
  }
}
```

注意这里的三个细节：一是 enum 限制了模型的选择空间，减少幻觉；二是 default 让模型在不确定时有安全回退；三是 minimum/maximum 防止模型请求过量数据导致性能问题。这些设计思路与后端 API 的参数校验完全一致。

## 三代工具调用技术演进

Agent 工具调用技术在过去三年经历了三代演进，每一代都在解决前一代的可靠性问题。

### 第一代：自由文本解析

最早的工具调用依赖模型在自由文本中输出特定格式的指令，例如 Action: search 或 TOOL_CALL: read_file(path="main.py")，然后 Harness 层用正则表达式或简单字符串匹配来解析。

这种方式极其脆弱。模型可能在 Action: 后面多打一个空格，或者把参数值用单引号而非双引号包裹，都会导致解析失败。更糟的是，模型有时会在推理过程中「假装」调用了工具（幻觉出一个工具名），而解析器无法区分真假。

后端的类比是：这相当于让服务间通信依赖「约定俗成的文本格式」而非结构化协议——稍有偏差就报错。

### 第二代：Function Calling / Tool Calling

2023 年起，OpenAI、Anthropic 等模型厂商推出了原生的 Function Calling（后统一称为 Tool Calling）能力。模型不再输出自由文本，而是输出结构化的 JSON 对象，包含工具名和参数键值对。

```json
{
  "tool": "search_code",
  "arguments": {
    "pattern": "class.*Handler",
    "file_extension": ".py",
    "max_results": 20
  }
}
```

这一代技术解决了格式一致性问题，但仍有局限：模型在生成 JSON 时可能产生语法错误（少一个括号、字段名拼写错误），或者在参数值中填入不符合 schema 的类型（给 integer 字段传字符串）。虽然概率不高，但在高并发的生产环境中，这些边缘 case 会累积成显著的故障率。

### 第三代：Grammar-Constrained Decoding

最新的技术方向是在 token 生成层面施加语法约束，确保模型输出的 JSON 100% 符合预定义的 schema。代表项目包括 Guidance（Microsoft）和 Outlines。

其原理是：在模型解码器的每一步，根据已生成的 token 和 JSON Schema 的语法规则，动态过滤掉不符合规则的候选 token。例如，如果 schema 要求 max_results 是整数，那么模型在生成该字段的值时，根本不可能输出字母字符。

Grammar-Constrained Decoding 将工具调用的合规率从约 95% 提升到接近 100%。后端的类比是：这相当于从「运行时参数校验」升级为「编译期类型检查」——错误在发生之前就被杜绝了。

图1：工具调用的完整链路（从请求到沙箱执行）

## MCP 协议：工具集成的标准化尝试

### 为什么需要 MCP

在 MCP（Model Context Protocol）出现之前，每个 Agent 框架都有自己的工具注册和调用方式。LangChain 有 @tool 装饰器，OpenAI 有 functions 参数，Anthropic 有 tool_use 块——工具生态的碎片化让「一个工具供多个 Agent 使用」变得异常困难。

Anthropic 在 2024 年底推出 MCP，试图解决这一问题。MCP 的核心愿景是：像 HTTP 统一了 Web 通信一样，用一个标准协议统一 Agent 与外部工具的交互。

### MCP 的核心概念

MCP 采用客户端-服务器架构，包含三个核心角色：

- Server（工具提供方）：暴露一组工具，每个工具附带名称、描述和参数 schema。Server 可以是本地进程（如文件系统访问），也可以是远程服务（如数据库查询）。
- Client（工具调用方）：通常是 Agent 的 Harness 层，负责发现 Server 提供的工具、发起调用、处理返回结果。

Transport（通信方式）：目前支持 stdio（本地进程间通信）和 SSE（Server-Sent Events，远程通信）。未来可能扩展为 gRPC 或 HTTP/2。

一个 MCP Server 的典型生命周期是：启动时向 Client 注册自己的能力清单（tools/list），Client 将这些工具的 schema 注入到 LLM 的上下文中。当 LLM 决定调用某个工具时，Client 通过 MCP 协议将调用请求发送给对应的 Server，Server 执行后返回结果。

### MCP 与传统 API Gateway 的对比

| 维度     | 传统 API Gateway            | MCP 协议                                     |
|----------|-----------------------------|----------------------------------------------|
| 调用方式 | HTTP REST / gRPC            | JSON-RPC over stdio / SSE                    |
| 服务发现 | 注册中心（Consul/Eureka）   | Server 启动时主动推送能力清单                |
| 参数描述 | OpenAPI / Swagger           | JSON Schema（与 Tool Calling 同源）          |
| 认证授权 | JWT / OAuth / API Key       | 依赖传输层（stdio 天然隔离，SSE 需额外 TLS） |
| 执行环境 | 服务进程直接执行            | Server 可运行在外部沙箱中                    |
| 适用场景 | 微服务间通信、外部 API 接入 | Agent 与工具的标准化集成                     |

从表格可以看出，MCP 不是 API Gateway 的替代品，而是其补充。MCP 解决的是「Agent 如何发现和调用工具」这一特定场景，而 API Gateway 解决的是「服务间如何通信」的通用问题。两者的关系，类似于 gRPC 与 REST 的关系——不是取代，而是在特定场景下提供更优解。

### 实际例子：文件系统 MCP Server

假设我们有一个文件系统 MCP Server，它向 Agent 暴露了 read_file、write_file、list_directory 三个工具。完整的交互流程如下：

- 工具发现：Agent 启动时，MCP Client 向文件系统 Server 请求 tools/list，获得三个工具的 schema。
- Schema 注入：Client 将这些 schema 格式化为系统提示的一部分，告知 LLM「你现在可以调用以下工具」。
- 工具调用：用户请求「读取 main.py 的内容」，LLM 生成 read_file(path="main.py") 的 JSON 调用。
- 权限检查：Client 检查该调用是否在当前权限策略允许范围内（例如，是否允许读取该路径）。
- 执行与返回：Server 在沙箱中执行实际的文件读取，将内容返回给 Client，Client 包装为 ToolMessage 追加到 LLM 上下文。

这个流程与微服务架构中的「服务注册发现 → API 网关路由 → 鉴权 → 服务调用 → 结果返回」几乎一一对应。后端工程师熟悉的 patterns，在 Agent 工具系统中全部复现了。

## 沙箱与权限模型

Agent 有了工具，就相当于有了「手脚」——可以读写文件、执行命令、调用外部 API。但这也意味着，一个被误导或出现幻觉的 Agent 可能造成真实的破坏。沙箱与权限模型是生产级工具系统的底线，不是可选项。

### 进程级隔离

在 Linux 上，bwrap（bubblewrap）是最轻量的沙箱方案。它利用 Linux 命名空间（namespace）和挂载隔离，为每个工具调用创建一个临时、最小化的文件系统视图。

```text
# 使用 bwrap 隔离文件系统访问
bwrap \
  --ro-bind /usr /usr \
  --ro-bind /lib /lib \
  --dir /tmp \
  --proc /proc \
  --dev /dev \
  --unshare-all \
  --die-with-parent \
  --chdir /sandbox \
  python /sandbox/tool_script.py
```

上面的命令创建了一个只读挂载 /usr 和 /lib 的沙箱，工具进程只能访问 /sandbox 目录下的文件。即使 Agent 请求「删除根目录」，沙箱内的进程也没有权限触及宿主系统。

在 macOS 上，sandbox-exec 提供了类似的机制，通过预定义的 profile 限制进程的权限：

```text
(version 1)
(allow default)
(deny file-write* (subpath "/"))
(allow file-write* (subpath "/tmp/sandbox"))
```

后端的类比非常直接：bwrap 和 sandbox-exec 就是 Agent 世界的 Docker 容器——轻量、一次性、用完即毁。

### Claude Code 的 deny-first 权限模型

Claude Code 采用「默认拒绝，逐条授权」的策略。当一个新工具首次被调用时，系统会暂停执行并向用户展示调用详情（工具名、参数、预期影响），由用户决定是否允许。这种设计与后端系统中「敏感操作需二次确认」的安全实践完全一致。

更进一步，Claude Code 的权限是细粒度的：不是「允许/拒绝所有文件操作」，而是「允许读取 src/ 目录，但禁止写入 config/ 目录」。这种能力在后端对应的是 ABAC（Attribute-Based Access Control）——基于资源属性动态决策。

### Stripe Minions 的「牛而非宠物」哲学

Stripe 的 Minions 系统采取了另一种思路：不是限制 Agent 在沙箱内的权限，而是让 Agent 运行在标准化的 EC2 实例上，赋予完整的 shell 权限，但每个实例都是一次性的——任务完成后立即销毁重建。

这种「牛而非宠物」（Cattle, not Pets）的哲学源自 DevOps 文化：不精心照料每一台服务器，而是把基础设施视为可替换的资源。对 Agent 来说，这意味着：Agent 可以任意操作其运行环境（甚至执行 rm -rf /），但破坏范围被限制在一个随时可以被替换的虚拟机内。

### 后端视角映射

工具系统的沙箱与权限设计，与后端的以下技术完全对应：

- bwrap / sandbox-exec ≈ Docker 容器 / K8s 安全上下文（Security Context）
- deny-first 模型 ≈ RBAC + 接口级鉴权（Spring Security 的 @PreAuthorize）
- 「牛而非宠物」≈ 不可变基础设施（Immutable Infrastructure）+ 自动扩缩容

## 工具过载：少即是多

回到本文开头的场景：Claude Code 有 40 个工具，Stripe Minions 只用 15 个。这背后的核心原则是——工具过载（Tool Overload）会显著降低 Agent 的决策质量。

### Vercel v0 的案例

Vercel 的 v0 产品在早期版本中为 Agent 提供了大量工具，涵盖代码生成、依赖安装、构建、部署等各个环节。但团队发现，Agent 频繁选错工具——例如，在需要安装依赖时调用了构建工具，或者在需要修改配置时调用了部署工具。

在分析失败案例后，Vercel 做了一次大胆的减法：移除了 80% 的工具，只保留最核心的几个。结果出乎意料——Agent 的任务完成率不仅没有下降，反而提升了。原因是模型的注意力不再被大量相似工具分散，每次选择的置信度更高。

### Claude Code 的懒加载机制

Claude Code 采用了另一种策略：虽然注册了 40 个工具，但每次会话只向模型注入与当前任务相关的工具 schema。例如，当用户请求「重构代码」时，只有 search_code、read_file、write_file 等代码相关工具的 schema 会被加载，而 run_shell_command、send_email 等无关工具的 schema 被隐藏。

这种「懒加载」机制将单次请求的工具 schema 体积缩减了约 95%，显著降低了上下文窗口的占用，同时保持了 Agent 在宏观层面的「工具丰富性」。

### 拆分决策的经验法则

当工具数量超过 10 个且功能存在重叠时，就应该考虑将单一 Agent 拆分为多个专业 Agent。这与微服务架构中的拆分决策逻辑一致：一个服务变得「臃肿」时，按领域边界拆分为多个服务，每个服务只暴露与其职责相关的接口。

例如，一个「全栈开发 Agent」可以拆分为「前端 Agent」（只暴露 CSS、HTML、组件相关工具）和「后端 Agent」（只暴露 API、数据库、缓存相关工具）。当需要全栈协作时，用一个「编排 Agent」负责协调两者。

### 后端视角映射

工具过载问题的后端类比：

- 工具系统 ≈ 微服务 API 网关（工具发现 ≈ 服务注册发现，工具调用 ≈ RPC）
- 工具 schema ≈ OpenAPI / Swagger 规范
- 工具过载 ≈ 微服务拆分决策（什么时候一个服务变成多个）
- 懒加载 schema ≈ 按需加载服务接口（减少网关配置体积）

## 代码实战：构建一个带权限检查的工具执行器

下面我们用 Python 实现一个最小但完整的工具执行器，包含工具注册、权限检查、参数验证、沙箱执行和异常处理。代码约 80 行，所有注释使用中文。

### Part 1：工具 Schema 定义

```python
# tools_schema.py
# 定义一组示例工具的 JSON Schema

TOOLS_SCHEMA = [
    {
        "name": "read_file",
        "description": "读取指定路径的文本文件内容。如果文件不存在或路径超出允许范围，返回错误信息。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件的绝对路径或相对于项目根目录的路径"
                }
            },
            "required": ["path"]
        }
    },
    {
        "name": "search_code",
        "description": "在代码库中搜索匹配给定正则表达式的代码片段。返回匹配的代码行及其所在文件路径和行号。",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "要搜索的正则表达式模式"
                },
                "max_results": {
                    "type": "integer",
                    "description": "最多返回的匹配数量",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100
                }
            },
            "required": ["pattern"]
        }
    },
    {
        "name": "run_tests",
        "description": "运行项目的测试套件。支持按文件或目录过滤。返回测试结果摘要，包括通过/失败数量和失败详情。",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "要运行的测试文件或目录路径，默认为整个项目"
                }
            }
        }
    }
]
```

### Part 2：带权限检查的工具执行器

```python
# tool_executor.py
import json
import re
import os
from typing import Any, Callable, Dict, List, Optional

class ToolExecutor:
    """带权限检查和参数验证的工具执行器"""

    def __init__(self, allowed_paths: Optional[List[str]] = None):
        # 注册可用的工具实现
        self.tools: Dict[str, Callable] = {
            "read_file": self._read_file,
            "search_code": self._search_code,
            "run_tests": self._run_tests,
        }
        # 权限策略：允许访问的路径前缀列表
        self.allowed_paths = allowed_paths or ["/project"]

    def _check_permission(self, path: str) -> bool:
        """检查给定路径是否在允许访问的范围内"""
        real_path = os.path.realpath(path)
        return any(real_path.startswith(os.path.realpath(allowed))
                   for allowed in self.allowed_paths)

    def _validate_params(self, schema: Dict, arguments: Dict) -> tuple[bool, str]:
        """根据 JSON Schema 验证参数"""
        required = schema.get("required", [])
        props = schema.get("properties", {})

        # 检查必填字段
        for field in required:
            if field not in arguments:
                return False, f"缺少必填参数: {field}"

        # 检查字段类型和取值范围
        for field, value in arguments.items():
            if field not in props:
                return False, f"未知参数: {field}"
            field_schema = props[field]
            expected_type = field_schema.get("type")
            if expected_type == "integer" and not isinstance(value, int):
                return False, f"参数 {field} 应为整数类型"
            if "minimum" in field_schema and value < field_schema["minimum"]:
                return False, f"参数 {field} 不能小于 {field_schema['minimum']}"
            if "maximum" in field_schema and value > field_schema["maximum"]:
                return False, f"参数 {field} 不能大于 {field_schema['maximum']}"

        return True, ""

    def execute(self, tool_name: str, arguments: Dict, schema: Dict) -> Dict[str, Any]:
        """
        执行工具调用，包含权限检查、参数验证、异常捕获和结果标准化。
        所有错误都被捕获并包装为结构化的返回结果，不会抛出异常。
        """
        # 步骤1：检查工具是否存在
        if tool_name not in self.tools:
            return {
                "status": "error",
                "error_type": "TOOL_NOT_FOUND",
                "message": f"未知工具: {tool_name}"
            }

        # 步骤2：参数验证
        valid, error_msg = self._validate_params(schema.get("parameters", {}), arguments)
        if not valid:
            return {
                "status": "error",
                "error_type": "INVALID_ARGUMENTS",
                "message": error_msg
            }

        # 步骤3：权限检查（如果参数中包含路径类字段）
        if "path" in arguments:
            if not self._check_permission(arguments["path"]):
                return {
                    "status": "error",
                    "error_type": "PERMISSION_DENIED",
                    "message": f"无权访问路径: {arguments['path']}"
                }

        # 步骤4：执行工具（带 try-catch，防止任何异常中断 Agent 循环）
        try:
            result = self.tools[tool_name](**arguments)
            return {
                "status": "success",
                "tool": tool_name,
                "result": result
            }
        except Exception as e:
            return {
                "status": "error",
                "error_type": "EXECUTION_FAILED",
                "message": str(e)
            }

    # --- 工具实现（模拟） ---

    def _read_file(self, path: str) -> str:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def _search_code(self, pattern: str, max_results: int = 10) -> List[Dict]:
        matches = []
        for root, _, files in os.walk("/project"):
            for fname in files:
                fpath = os.path.join(root, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        for i, line in enumerate(f, 1):
                            if re.search(pattern, line):
                                matches.append({
                                    "file": fpath,
                                    "line": i,
                                    "content": line.strip()
                                })
                                if len(matches) >= max_results:
                                    return matches
                except Exception:
                    continue
        return matches

    def _run_tests(self, target: str = ".") -> Dict:
        # 模拟运行测试，实际项目中会调用 pytest/unittest
        return {"passed": 42, "failed": 0, "target": target}
```

这个执行器的设计遵循了几个关键原则：

永不抛出异常：所有错误都被捕获并包装为结构化的 error 结果返回给 LLM。这样 LLM 可以基于错误信息自行修正（例如，路径不存在时换一个路径重试），而不是让整个 Agent 循环崩溃。

权限检查与业务逻辑分离：_check_permission 是一个独立的步骤，不混入具体的工具实现。这与后端中「鉴权层独立于 Service 层」的设计一致。

参数验证前置：在执行任何有副作用的操作之前，先验证参数合法性。这避免了「因为参数错误导致写了一堆脏数据，然后回滚」的麻烦。

工具系统是 Agent 的「手脚」，而 Harness 工程师的任务就是设计一套让这双手脚既能灵活操作、又不会乱碰不该碰的东西的完整基础设施。这与后端工程师设计 API 网关、配置容器安全策略、制定微服务拆分原则的工作本质上是同一类问题——让不可靠的组件在可靠的约束下运行。
