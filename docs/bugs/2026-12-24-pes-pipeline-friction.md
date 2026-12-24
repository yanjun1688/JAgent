# PES 管线接缝与工具链摩擦 Bug 报告（2026-12-24）

> 本文档整理自近期真实联调（`job_b546ba644c00`、`job_07e6393e0b84`、`req_d8fe7371f828`、`req_873ae7f4d441` 等）暴露出的 5 处框架接缝问题，附带精确代码定位、复现日志、修复方案与回归验收命令，便于直接交给任意开发工具按 Red → Green TDD 修复。

---

## 一、问题总览

| 编号 | 严重度 | 所属模块 | 一句话现象 |
|---|---|---|---|
| **BUG-01** | P0 | `src/jagent/pes/harness/binding.py` | 绑定强类型校验不支持 JSON Schema 联合类型（如 `["integer", "null"]`），导致 `fs.read(max_lines=200)` 被误杀 |
| **BUG-02** | P0 | `src/jagent/pes/subagents/coderunner/adapter.py` | `code_runner` 与会话工作区仅单向同步（出→入可写，入→出不可读），导致子代理读不到上游落盘的 JSON/MD 文件 |
| **BUG-03** | P1 | `src/jagent/pes/adapters/apifox_tools.py` | `apifox.export_folder` 对真实 Apifox `listEndpointFolders` 响应结构解包兼容不足，未展开子目录导致 `total=0` |
| **BUG-04** | P1 | `src/jagent/pes/subagents/bounded/`（`explore`） | `explore` 过滤 `namespaces` 时大小写敏感，`namespaces=["apifox"]` 无法匹配服务名 `Apifox`，直接报 `no_readonly_tools` |
| **BUG-05** | P2 | `src/jagent/pes/harness/binding.py` | 跨步绑定表达式遇到含 `.` 的键名（如 `{{t4.output_files.'outputs/green-sketch-apis.md'}}`）按路径切分报错 |

---

## 二、逐项详情与修复建议

### BUG-01：`binding.py` 不支持 JSON Schema 联合类型（`["integer", "null"]`）
- **定位**：`src/jagent/pes/harness/binding.py`（`coerce_to_schema` 第 125–136 行及 `_coerce_scalar`）
- **复现日志**（`job_b546ba644c00` / Epoch 1 `req_d8fe7371f828`）：
  - Planner 合法调用 `fs.read(path="green_sketch_apis.md", max_lines=200)`。
  - 框架报错：`invalid_args: binding failed: max_lines: 需要 ['integer', 'null']，得到 200`。
  - 影响：每次带 `max_lines` 等可空整型参数都会白白失败并消耗 1 次宝贵的 `replan` 额度。
- **根因**：`fs.read` 的 `args_schema` 中 `max_lines` 声明为 `{"type": ["integer", "null"]}`，而 `_coerce_scalar(value, declared)` 只识别字符串形式的类型名（`"integer"` / `"string"` / `"number"` / `"boolean"`），遇到 `list` 直接抛出 `TypeError`/`ValueError`。
- **修复建议**：
  1. 在 `coerce_to_schema` / `_coerce_scalar` 中支持 `declared` 为 `Sequence[str]`（联合类型列表）：
     - 若 `"null"` 在列表中且 `value is None`，直接返回 `None`。
     - 依次尝试非 `"null"` 候选类型进行标量对齐，命中首个合法类型即返回；全部失败再抛 `BindingError`。
  2. 补充单元测试覆盖 `["integer", "null"]` 传入 `200`、`"200"`、`None` 与 `"abc"` 四种情况。

---

### BUG-02：`code_runner` 沙箱无法读取当前会话工作区已有文件
- **定位**：`src/jagent/pes/subagents/coderunner/adapter.py`（`_run_tool`，第 191–215 行）
- **复现日志**（`job_b546ba644c00` / Epoch 2 `req_873ae7f4d441`）：
  - 上游 `t1 apifox.export_folder` 已成功将 391KB 接口清单写入工作区 `project_5928245_all_apis.json`。
  - 下游 `t3 code_runner` 在空临时沙箱目录执行，反复 `open('project_5928245_all_apis.json')` 报 `FileNotFoundError`，连续重试 9 次后因 `budget_exhausted:max_turns` 失败。
- **根因**：此前仅实现了 `_sync_outputs_to_workspace`（沙箱 `outputs/` → 会话 `workspace`），未在启动 `LocalEphemeralEnv` 前把会话 `workspace` 中的已有文件同步/挂载进沙箱工作目录。
- **修复建议**：
  1. 在 `build_coderunner_bundle` 的 `_run_tool` 启动 `runner.run(...)` 之前（或通过 `CodeRunTask` 增加可选 `seed_files` / `workspace_dir`）：
     - 将 `_workspace` 下的普通文件（做好单文件大小上限如 ≤ 10MB、总大小上限如 ≤ 30MB 与路径安全检查，跳过隐藏目录/大二进制）复制到沙箱工作目录（或 `workspace/` 子目录，并在 `CodeRunner` 系统提示中明确可见文件清单）。
  2. 保留现有的 `_sync_outputs_to_workspace`（写回机制），形成 **会话工作区 ↔ `code_runner` 沙箱** 的双向文件闭环。
  3. 注意：`code_runner` 的 `test_coderunner_*` 现有测试需全部保持通过。

---

### BUG-03：`apifox.export_folder` 对真实 Apifox `listEndpointFolders` 响应解包不完整
- **定位**：`src/jagent/pes/adapters/apifox_tools.py`（`_call_read_method` 与 `_fetch_endpoints`）
- **复现日志**（`job_b546ba644c00` / Epoch 1 `req_d8fe7371f828`）：
  - 传入 `project_id=5928245, folder_id=52001072`（已知 `52001072` 下有 50+ 个 `apiDetailFolder.*` 子目录），但返回 `folders_scanned=[52001072], total=0`。
  - 而同一次任务 Epoch 2 不传 `folder_id` 时，`apifox.export_folder` 正常拉回了 391KB 全量接口，说明 MCP 鉴权与 `listEndpoints` 均正常，问题出在目录树响应解包。
- **根因**：`_fetch_endpoints` 假定 `listEndpointFolders` 返回顶层 `list`；而真实 Apifox 云端 MCP 在部分情况下可能返回包装字典（如 `{"items": [...]}` / `{"folders": [...]}` / `{"data": [...]}`）或带 `data` 包装的 `structuredContent`，导致 `isinstance(raw_folders, list)` 为假，退化为只扫描 `[52001072]` 自身。
- **修复建议**：
  1. 在 `_extract_folder_list(raw_folders)` 中做健壮解包：若为 `list` 直接返回；若为 `dict`，依次探测 `"items"` / `"folders"` / `"data"` / `"list"` 中的列表字段。
  2. **真环境验证**：用项目 `5928245` + 目录 `52001072` 现场调用一次 `apifox.export_folder`（或加可跳过在线冒烟测试），确认 `folders_scanned` 包含子目录且 `total > 0`。

---

### BUG-04：`explore` 命名空间过滤大小写敏感
- **定位**：`src/jagent/pes/subagents/bounded/`（构造 `explore` 只读工具集处，检索 `namespaces`）
- **复现日志**（`job_07e6393e0b84` Epoch 3、`job_b546ba644c00` Epoch 2）：
  - 用户配置的 MCP 服务 ID 为 `Apifox`（工具前缀 `Apifox.*`），模型习惯性传入 `namespaces=["apifox"]`，直接报错 `explore error: no_readonly_tools`。
- **根因**：命名空间前缀匹配采用了区分大小写的字符串比较。
- **修复建议**：
  1. 将 `namespaces` 匹配与工具前缀检查统一转为 `.lower()` 比较。
  2. 补充单测：注册 `Apifox.readMethod`（readonly/none），传入 `namespaces=["apifox"]` 应正常命中工具。

---

### BUG-05：跨步引用解析不支持含 `.` 的映射键名
- **定位**：`src/jagent/pes/harness/binding.py`（引用路径解析 `parse_ref` / `walk`）
- **复现日志**（`req` 历史调用）：
  - 上游 `code_runner` 返回 `output_files: {"outputs/green-sketch-apis.md": "..."}`。
  - 下游绑定 `{{t4.output_files.'outputs/green-sketch-apis.md'}}` 时，解析器按 `.` 切分，报错：`output_files.'outputs/green-sketch-apis not found; available: outputs/green-sketch-apis.md`。
- **根因**：路径切分器未处理单/双引号包裹的带点号键名（`'outputs/green-sketch-apis.md'`）。
- **修复建议**：
  - 支持带引号段（`.'key.with.dot'` 或 `["key.with.dot"]`）作为单个字面量键名，或在完善 BUG-02 后减少对 `output_files.<filename>` 键名引用的依赖。

---

## 三、修复顺序与验收门禁

建议修复优先级：**BUG-01 → BUG-02 → BUG-04 → BUG-03 → BUG-05**。

每次修改后在仓库根目录（`D:\Project\JAgent`）执行以下全量门禁：
```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
uv run pytest -q tests
```

全部通过后，可在工作台用真实用例验收端到端闭环：
1. `用 apifox_export_folder 拉取项目 5928245 目录 52001072（green-sketch）下的全部接口，保存到 green_sketch_apis.md`
2. `根据 green_sketch_apis.md 用 code_runner 生成 pytest 接口测试 test_green_sketch.py，然后用 test_run_pytest 运行并输出测试报告`
