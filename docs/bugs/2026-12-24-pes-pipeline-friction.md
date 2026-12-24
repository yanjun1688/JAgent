# PES 管线接缝与工具链摩擦 Bug 报告（2026-12-24）

> 状态：**已修复（2026-12-24）**。本文整理自近期真实联调 `job_b546ba644c00`、`job_07e6393e0b84` 以及历史会话 `s_25941b4fc8ae` 暴露的 5 处框架接缝问题，给出代码定位、真实事件日志、根因、修复顺序和统一验收命令。下文保留修复前的诊断口径；最终实现与验证记录见第四节。
>
> 代码行号以 `55bf746` 为基线。事件 `seq` 是 2026-12-24 本机 `data/pes/events.db` 的快照序号；按 `job_id` / `run_id` 也能回查同一事实。

## 一、问题总览

| 编号 | 严重度 | 所属模块 | 现象 | 修复提交 |
|---|---|---|---|---|
| **BUG-01** | P0 | `src/jagent/pes/harness/binding.py` | 参数对齐不支持 JSON Schema 的 `["integer", "null"]` 联合类型；`fs.read(max_lines=200)` 被误判为 `invalid_args` | `2b00b27` |
| **BUG-02** | P0 | `src/jagent/pes/subagents/coderunner/adapter.py` | `code_runner` 沙箱只拿到显式 `inputs`，看不到当前会话工作区已经落盘的 JSON/Markdown，最后耗尽 `max_turns` | `0866393` |
| **BUG-03** | P1 | `src/jagent/pes/adapters/apifox_tools.py` | `apifox.export_folder` 没拆开 `content[0].text` 里的 `{"success": true, "data": [...]}`，把 121 个目录当成 0 个，只扫根目录并得到 `total=0` | `d302019` |
| **BUG-04** | P1 | `src/jagent/pes/subagents/bounded/runtime.py` | `explore` 的 `namespaces` 匹配区分大小写；`namespaces=["apifox"]` 匹配不到注册名为 `Apifox.*` 的工具，直接报 `no_readonly_tools` | `81cb03c` |
| **BUG-05** | P2 | `src/jagent/pes/reference_path.py` | 引用语法没有带引号的字符串键段；`{{t4.output_files['outputs/green-sketch-apis.md']}}` 在点号处被切碎，绑定失败 | `cd4ae09` |

## 二、逐项定位、证据与修复

### BUG-01：参数对齐不认识联合类型 `["integer", "null"]`

**代码定位**
- `src/jagent/pes/harness/binding.py:118-136`：`coerce_to_schema` 取出 `declared = declared_spec.get("type")`，捕获 `(TypeError, ValueError)` 后转成 `BindingError`。
- `src/jagent/pes/harness/binding.py:159-205`：`_COERCERS` 只登记四个字符串类型名；`_coerce_scalar` 直接执行 `_COERCERS.get(declared)`。这里 `declared` 是 `list`，`dict.get(list)` 会抛 `TypeError: unhashable type: 'list'`，被统一报成参数类型不符。

**真实日志（`job_b546ba644c00` Epoch 1，`req_d8fe7371f828`）**
- `plan.proposed`（seq 2948）合法生成 `fs_read(path="green_sketch_apis.md", max_lines=200)`；冻结快照里 `max_lines.type` 确为 `["integer", "null"]`（seq 2949）。
- `step.finished`（seq 2958，t2）原样记录：

```text
status: failed
error_code: invalid_args
error_message: binding failed: max_lines: 需要 ['integer', 'null']，得到 200
observations.ok: false
```

该失败随后被分类为 `deterministic`，并触发一次 `commitment.decided{decision: "replan"}`（seq 2962）；重规划只能去掉 `max_lines` 绕过。

**根因**
`_coerce_scalar(value, declared)` 假设 `declared` 是可哈希的字符串。JSON Schema 的联合类型用列表表达，因此在进入任何转换逻辑之前就异常，`200` 本身完全合法。

**修复建议（先写失败用例）**
1. 在 `_coerce_scalar` 开头显式处理非字符串的 `declared`（`Sequence[str]` 且排除 `str/bytes`）：`value is None` 且候选含 `"null"` 时返回 `None`；按声明顺序尝试每个非 `"null"` 分支，命中合法转换即返回；全部失败再交给现有 `BindingError`。
2. 不要改变现有单类型 `integer/number/boolean/string` 的宽松对齐规则。
3. 回归至少覆盖 `200`、`"200"`、`None`、`"abc"` 四个输入，并断言 `"abc"` 仍报 `BindingError`。

---

### BUG-02：`code_runner` 沙箱读不到会话工作区的已有文件

**代码定位**
- `src/jagent/pes/subagents/coderunner/adapter.py:222-242`：`_run_tool(args, _workspace, timeout)` 只把 `goal` 和 `inputs` 装进 `CodeRunTask`，第 236 行直接 `runner.run(task, ...)`；`_workspace` 仅在成功后交给 `_sync_outputs_to_workspace` 写回（第 237-241 行）。不存在从工作区播种到沙箱的路径。
- `src/jagent/pes/subagents/coderunner/adapter.py:148-167`：`_sync_outputs_to_workspace` 的方向只有沙箱 `outputs/` → 工作区。
- `src/jagent/pes/subagents/coderunner/runtime.py:89-97`：每次新建 `env` 后只写 `inputs/inputs.json`（内容为 `task.inputs`），然后进入循环。
- `src/jagent/pes/subagents/coderunner/env.py:95-110`：`LocalEphemeralEnv` 每次用新的 `tempfile.mkdtemp(prefix="jagent_cr_")`，没有外部工作区挂载。

**真实日志（`job_b546ba644c00` Epoch 2，`req_873ae7f4d441`）**
- 上游 t1 成功（seq 2991）：`ok=true`，`output_path="project_5928245_all_apis.json"`，`bytes=391031`，`total=100`，文件已经在该 Job 的工作区。这里“total=100”只是第一页，**不能**称为全量。
- 下游 t3 `code_runner` 的 `goal` 明确要求读取该文件，`inputs` 只有 `{"export_path": "{{t1.output_path}}"}`（绑定后是文件路径字符串）。
- `step.finished`（seq 3017）的真实结果：

```text
error_code: tool_exception
error_message: code_runner unresolved: budget_exhausted:max_turns
observations.ok: false
observations.metrics: {"turns": 10, "execs": 9, ...}
observations.output_files: {}
```

- 完整 NDJSON journal 是 `artifact_id=0a598f50cccea5ae32751950786034e5bb90677278d5885fa93d59c4be63064b`（`data/pes/artifacts/0a/` 下）。关键原文：

```text
files ['inputs', 'inspect.py', 'main.py']
cwd C:\Users\1\AppData\Local\Temp\jagent_cr__1pxt9uc\work
inputs: ['inputs.json']
...
inputs/project_5928245_all_apis.json False None
project_5928245_all_apis.json False None
budget_exhausted:max_turns
```

即：整个 journal 中**没有 `FileNotFoundError`**，也不是“报同样错误重试 9 次”。实际是 9 次 exec / 10 个 turn 的探索：沙箱里始终只有脚本和含 `export_path` 字符串的 `inputs/inputs.json`，模型最后用 `exists()` 明确观察到目标文件不存在，随后预算耗尽。排查时不要把这条证据误写成异常堆栈。

**根因**
`CodeRunTask.inputs` 是显式结构化值，不是宿主工作区快照。`_sync_outputs_to_workspace` 只实现出向写回，没有入向播种；调用方 `_run_tool` 手里的 `_workspace` 在运行前完全没有被使用。上游成功落盘不等于下游沙箱可见。

**修复建议（先写失败用例）**
1. 在 `runner.run` 创建沙箱之后、模型第一轮之前，把当前会话工作区里允许的普通文件复制进沙箱根目录（或固定可见目录），并把文件清单告知 `CodeRunner`。可以由 `CodeRunTask` 增加可选的种子文件映射 / 工作区快照；适配器负责从 `_workspace` 取快照，runtime 负责写入，避免让 workflow 层直接依赖宿主路径。
2. 设定边界：只收普通文件；做真实路径校验防穿越；设单文件和总量上限（例如 10MB / 30MB，可调）；跳过隐藏目录、缓存、密钥/凭据和大二进制；不要覆盖保留的 `inputs/inputs.json`、`outputs/` 或模型脚本。保持沙箱副本语义，不要把宿主路径直接暴露给执行进程。
3. 保留现有出向 `_sync_outputs_to_workspace`，形成工作区 ↔ 沙箱双向闭环；既有 `test_coderunner_*` 必须继续通过。
4. 回归至少覆盖：上游文件可见、超限/隐藏/越界文件不进入、出向写回不回退，以及宿主文件与沙箱写入互不直接污染。

---

### BUG-03：`apifox.export_folder` 没解开真实 `listEndpointFolders` 的响应信封

**代码定位**
- `src/jagent/pes/adapters/apifox_tools.py:105-119`：`_call_read_method` 只在存在字典型 `structuredContent` 时取 `sc["data"]`。真实返回走 `content` 分支：第 116 行 `json.loads(first["text"])` 后把整个对象原样返回，没有取 `data`。
- `src/jagent/pes/adapters/apifox_tools.py:230-232`：`_fetch_endpoints` 只接受 `isinstance(raw_folders, list)`；收到字典时 `folder_list=[]`，`_collect_target_folders` 只能退化为 `[root_folder_id]`。
- 对照：普通 `Apifox.readMethod` 工具走 `src/jagent/pes/adapters/mcp.py:223-236` 的 `_extract`，该处会返回 `structured["data"]`。专用导出器绕过了这层归一化。

**真实日志（`job_b546ba644c00` Epoch 1，`req_d8fe7371f828`）**
- t1 调用 `project_id=5928245, folder_id=52001072`，返回 `ok=true` 但（seq 2954）：

```text
folders_scanned: [52001072]
total: 0
sample_endpoints: []
bytes: 161
```

- `job_07e6393e0b84` Epoch 1 的普通 `Apifox.readMethod(listEndpointFolders)`（seq 2870）却成功拿到 121 个目录的数组；这说明 MCP 鉴权和目录接口本身可用。
- 2026-12-24 本机只读复测同一真实接口：MCP `tools/call` 回来只有 `content`，没有 `structuredContent`；`json.loads(raw["content"][0]["text"])` 的键是 `["success", "data"]`，`data` 是含 121 项的列表，`52001072` 直接带 31 个 `apiDetailFolder.*` 子节点。把这份真实 `data` 喂给当前 `_collect_target_folders`（`max_folders=100`）可枚举出 71 个待扫目录。也就是说，数据没缺，是在信封处被丢掉了。

**根因**
`_call_read_method` 的 `content[0].text` 分支只做了 JSON 解析，没解 MCP 服务器的 `{"success": true, "data": ...}` 信封；随后 `_fetch_endpoints` 把“不是 list”误当成“没有目录”。这不是 Apifox 权限问题，也不是 `listEndpoints` 失败。

**修复建议（先写失败用例）**
1. 在 `_call_read_method` 的 `content` 分支返回前统一拆信封（例如解析结果中 `success` 为真且存在 `data` 时返回 `data`），或抽取公共归一化函数供结构化内容与文本内容共用；保持 `structuredContent` 的原兼容行为。只在真正拿到列表后把目录送入 `_collect_target_folders`。
2. 单测必须用真实形状 `content[0].text = json.dumps({"success": True, "data": folders})`，断言解析结果为列表且 `_fetch_endpoints` 递归扫描子目录；不要只测 `{"items": [...]}` 等猜测形状。再补 `structuredContent` 兼容用例。
3. 真实验收时传 `max_folders=100`：本机快照需覆盖 71 个节点，默认 30 仍会截断，不能拿 `max_folders=30` 的结果证明“全部目录”。断言 `folders_scanned` 含 `52451929` 等子目录且 `total > 0`。自动化测试离线运行，在线冒烟可独立标为可选。

---

### BUG-04：`explore` 的命名空间过滤大小写敏感

**代码定位**
- `src/jagent/pes/subagents/bounded/runtime.py:41-52`：`_matches_namespace` 对 `ns == "local"` 和 `tool_name.startswith(f"{ns}.")` 均做区分大小写的比较。
- `src/jagent/pes/subagents/bounded/runtime.py:74-76`：`filter_readonly_tools` 用这个谓词过滤；第 138-140 行在结果为空时记 `no_readonly_tools` 并返回 ERROR。

**真实日志**
- `job_07e6393e0b84` Epoch 3（`req_de52bdf246e7`，seq 2904，t1）传 `namespaces=["apifox"]`，11ms 后返回 `error_code=tool_exception`、`error_message=explore error: no_readonly_tools`、`metrics.iterations=0`。
- `job_b546ba644c00` Epoch 2（`req_873ae7f4d441`，seq 3002，t3）同样传 `namespaces=["apifox"]`，7ms 后同一错误。

**根因**
该会话的 MCP 工具名以服务名 `Apifox.` 开头（如 `Apifox.discoverMethods`、`Apifox.readMethod`）。`_matches_namespace("Apifox.readMethod", ["apifox"])` 走 `"Apifox.readMethod".startswith("apifox.")` 得到 false，所有工具被过滤掉；空集合又直接落成 `no_readonly_tools`。

**修复建议（先写失败用例）**
1. 只在命名空间**匹配**时做大小写无关比较（两侧统一 `.lower()` / `.casefold()`，包含 `local` 分支），不要把工具原始注册名改小写。
2. 单测 `_matches_namespace("Apifox.readMethod", ["apifox"]) is True`，并加 `filter_readonly_tools` 正向用例；同时保留只读、无副作用、非嵌套过滤门槛，不能让不匹配的任意工具混入。

---

### BUG-05：跨步引用不支持带引号的含点号键名

**代码定位**
- `src/jagent/pes/reference_path.py:31-36`：`REFERENCE_PATTERN` 与 `_SEGMENT`；`_SEGMENT = r"[^.\[\]]+|\[\s*(-?\d+)\s*\]"` 只认识普通名字段和**数字**下标，不认识引号字符串。
- `src/jagent/pes/reference_path.py:101-108`：`_segments` 用上述正则扫描，带点号的键必然被拆开。
- `src/jagent/pes/reference_path.py:111-120` 的 `parse_reference` 被 `binding.resolve` 调用；报错渲染后变成 `BindingError`。`harness/binding.py` 本身不再实现语法。

**真实日志（`s_25941b4fc8ae`，`req_a63bb8d655a2`，t5）**
- 冻结计划实际写的是：

```text
content: {{t4.output_files['outputs/green-sketch-apis.md']}}
```

- t4 成功产出了 `outputs/green-sketch-apis.md` 和 `outputs/result.json`。随后 `step.finished`（seq 2820；重规划后 seq 2828 重复）返回：

```text
error_code: invalid_args
error_message: binding failed: output_files.'outputs/green-sketch-apis not found; available: outputs/green-sketch-apis.md, outputs/result.json
```

- 用当前代码复现：`parse_reference(...)` 得到 `('output_files', "'outputs/green-sketch-apis", "md'")`。这是缺失字符串键段能力后按点号误切，而不是值不存在。

**根因**
引用语法仅文档化了 `name | [integer]`。模型使用了常见的 `['literal.key']` 写法；扫描器不识别引号/方括号字符串，`.` 被无条件当成分隔符，最终把文件键切成了两段不存在的名字。

**修复建议（先写失败用例）**
1. 扩展引用语法支持带引号字符串键段（至少 `['key.with.dot']` 和 `["key.with.dot"]`，如能同时支持 `.'quoted.key'` 更完整）；扫描必须先识别带引号的整体，不能先按 `.` split。同步更新模块顶部的语法说明。
2. 注意规划期校验与执行期绑定共用 `reference_path.py`，两处应同时接受新语法；保持 `[0]` / `[-1]` 数字下标、普通 `a.b`、转义引号、空键、未闭合引号等边界行为确定，并让 `Reference.text` 的渲染可回读或明确保持诊断用途。
3. 回归至少覆盖：单/双引号含点号键、值与真实 `output_files` 字典一致、混合 `items[0].data` 仍工作、未闭合/非法引号在计划期明确拒绝。按建议先不依赖“修完 BUG-02 后让 Planner 换写法”来规避。

## 三、修复顺序与统一门禁

建议顺序：**BUG-01 → BUG-02 → BUG-04 → BUG-03 → BUG-05**。先去掉参数对齐和文件可见性的两个 P0 阻塞，再处理两个改一处即可解的快速失败（大小写、目录信封），最后动规划/执行共用的引用语法，避免把它们混进同一批修改。每项独立写 Red → Green 测试并单独提交。

在仓库根目录执行与 `.pre-commit-config.yaml` / `pyproject.toml` 一致的统一门禁：

```powershell
uv run ruff check src tests scripts
uv run ruff format --check src/jagent
uv run mypy src/jagent
uv run python scripts/check_craftsmanship.py
uv run pytest -q tests
```

修复前在未改动 `src/` 的基线上实跑：五条命令均 exit 0，pytest 为 **370 passed**（3 条第三方弃用警告；craftsmanship 有 28 条既有非阻断 WARN）。

五项修复全部落地后再次执行同一组命令：五条仍全部 exit 0；pytest 为 **394 passed**（新增 24 条回归用例，3 条第三方弃用警告）；ruff format 覆盖 75 个文件，mypy 75 个源文件无问题，craftsmanship 28 条均为既有非阻断 WARN。

全通过后再做真实链路验收。需要已配置可用的 LLM、Apifox MCP 凭据和本地后端；当前本机后端为 `http://127.0.0.1:8021`，未启动时先在仓库根目录运行 `.\scripts\start_local.ps1`（或只运行 `uv run python -m jagent.pes`）。`code_runner` / `test.run_pytest` 是不可逆能力，工作台里遇到审批请点批准。

```powershell
function Send-JAgentJob([string]$Goal) {
    $payload = @{ goal = $Goal; max_epochs = 3; background = $true } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8021/jobs' `
        -ContentType 'application/json; charset=utf-8' `
        -Body ([Text.Encoding]::UTF8.GetBytes($payload))
}
function Wait-JAgentJob([string]$JobId) {
    do {
        Start-Sleep -Seconds 5
        $view = Invoke-RestMethod "http://127.0.0.1:8021/jobs/$JobId"
    } until ($view.terminal)
    $view
}

$job1 = Send-JAgentJob '用 apifox_export_folder 拉取项目 5928245 目录 52001072（green-sketch）下的全部接口，保存到 green_sketch_apis.md，并挑几条具体接口告诉我。'
$view1 = Wait-JAgentJob $job1.job_id
$view1 | Select-Object job_id,status,outcome,reason,terminal

$job2 = Send-JAgentJob '根据 green_sketch_apis.md 用 code_runner 生成 pytest 接口测试 test_green_sketch.py，然后用 test_run_pytest 运行并输出测试报告。'
$view2 = Wait-JAgentJob $job2.job_id
$view2 | Select-Object job_id,status,outcome,reason,terminal
```

验收必须看证据，不能只看 `outcome=completed`：

1. 第一单：`outcome=completed`；`apifox.export_folder` 成功结果不再只有根目录，包含子目录（如 `52451929`）且 `total > 0`；工作区 `green_sketch_apis.md` 正文的接口数 > 0（修复前该文件只有“共导出 0 条接口”的 167 字节空表）。再次核对 `fs.read(max_lines=200)` 可成功，或由 BUG-01 单测覆盖这条参数路径。
2. 第二单：`outcome=completed`；`code_runner` 不再以 `budget_exhausted:max_turns` 收尾，能读到上游 Markdown 并生成 `test_green_sketch.py`；`test.run_pytest` 返回结构化报告且实际执行的用例数 / 通过数为正。若生成测试自身因接口凭据/环境失败，要按报告逐条区分，不能把 `completed` 当作测试全绿。
3. 事件账本中不再出现 `binding failed: max_lines`、`explore error: no_readonly_tools`、`binding failed: output_files.'outputs/green-sketch-apis` 或 `budget_exhausted:max_turns`。工作区文件是否存在、测试是否执行等，以 `step.finished.observations` 和产物为准。

> 范围提醒（不另立编号）：现有 `apifox.export_folder` 在 `folder_id=None` 分支只取 `page=1, pageSize=100`，实跑观测为 `total=100`；这次只把“成功返回的响应可正常解析”作为 BUG-03 的事实，**不把那次 391KB / 100 条称为全量**。如后续验收以“项目全部接口”为口径，应另开分页覆盖问题，不要混进本报告 5 项。

## 四、修复落地与架构说明（2026-12-24）

实际修复顺序为 **BUG-01 → BUG-02 → BUG-03 → BUG-04 → BUG-05**。每项均独立 Red → Green 并通过全部门禁后提交；表中修复提交可直接对照 `git show`。

1. **BUG-01**：在共用的纯函数层新增 `schema_type_names()`，让执行期 coercion 与规划期 Y1 预测都按同一份 JSON Schema `type` 归一逻辑读取联合类型。`_coerce_scalar` 按声明顺序尝试非 null 分支；规划期也不会再漏掉 nullable 入参的容器/标量错配。
2. **BUG-02**：新增 `coderunner/workspace.py` 封装“会话工作区 → 临时沙箱”的只读快照策略：可见普通文件、字节/数量上限、排除隐藏/缓存/保留目录/符号链接。`CodeRunner.run(..., seed_files=...)` 只接受副本，模型提示以独立不可信围栏列出文件；`CodeRunTask`/规划期输入 Schema 不变。沙箱写入不会反向修改宿主文件，原有 `_sync_outputs_to_workspace` 出向写回保留。
3. **BUG-03**：把 `mcp.py` 的结果解包提升为共用的 `extract_mcp_result()`。通用 MCP 工具与专用 `apifox.export_folder` 现在共用同一层 `content` / `structuredContent` / `success:false` 归一化，删除 apifox 中手写的半套解包。
4. **BUG-04**：`_matches_namespace` 只在匹配比较时统一 `casefold()`，工具注册名称保持不变；只读/无副作用/非嵌套的过滤门槛未放宽。
5. **BUG-05**：`reference_path.py` 用一个引号感知的扫描器替代按字符类切分；支持 `['a.b']`、`["a.b"]`、`.'a.b'` 与转义，`Reference.text` 对特殊键输出可回读的 JSON 字符串下标。规划期校验与执行期绑定共用同一 `Reference.segments`；新增语法诊断并让 `check_references` 在冻结前拒绝未闭合引号/方括号。

**修复后真实验证**：2026-12-24 本机对项目 `5928245`、目录 `52001072`、`max_folders=100` 实际执行一次只读 `apifox.export_folder`。结果 `ok=true`、`folders_scanned` 共 **71** 个且包含 `52451929`、`total=830`、`sample_endpoints` 8 条，临时工作区 Markdown 正常写入。它验证了 BUG-03 的真实目录信封与递归路径；没有调用真实 LLM 跑完整 Job。上线前仍建议按上一节启动新代码，人工完成两单真实 E2E 审批并核对证据。
