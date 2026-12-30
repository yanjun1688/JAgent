# JAgent 核心隐式不变量形式化规约、证明与反例修复记录

本文档记录 JAgent（API 测试平台 + AIOps 运维平台）的全部核心隐式不变量、形式化证明思路，以及通过 Hypothesis 属性测试发现并修复的真实反例。

---

## 1. 隐式不变量清单与形式化证明

### I1. 写操作审批门禁不可绕过（Write-Gate Totality）
- **规约**：$\forall c \in \text{cases},\ \text{require\_write\_approval}=\top \land c.\text{method} \in \{\text{POST}, \text{PUT}, \text{PATCH}, \text{DELETE}\} \implies \text{step}.\text{is\_write}=\top \land \text{step}.\text{needs\_approval}=\top$。
- **证明**：`build_execution_plan` 忽略用户/LLM 传入的 `is_write` 布尔标志，直接按枚举集合成员判定 `is_write = method in _WRITE_METHODS`，再赋 `needs_approval = bool(require_write_approval and is_write)`。由构造可知无论输入 `is_write=False` 与否，结论恒成立。

### I2. 执行计划完整性与终止性（Plan Totality & Cycle Safety）
- **规约**：$\forall \text{cases},\ \text{len}(\text{build\_execution\_plan}(\text{cases})) = |\{c \in \text{cases} \mid c.\text{enabled}\}|$，且对任意含环/悬空 `depends_on` 必在 $O(V+E)$ 步内终止。
- **反例发现与修复**：原实现使用 `by_id = {str(c.get("id") or f"s{i}"): c ...}`，当两个启用用例携带相同 `id` 时后者会静默覆盖前者，导致 $\text{len}(\text{steps}) < |\text{enabled}|$。现已修复为去重主键 `raw_id if raw_id not in by_id else f"{raw_id}#{i}"`，结合单调递增的 `visited` 集合，归纳证明每个启用节点恰访问一次、无无限递归、零丢失。

### I3. 路径参数零残余花括号（Resolved Path Safety）
- **规约**：$\forall p \in \Sigma^*,\ v \in \text{Map},\ \text{out} = \text{\_resolve\_openapi\_path\_params}(p, v) \implies \text{'\{'} \notin \text{out} \land \text{'\}'} \notin \text{out}$（假设无未闭合单括号）。
- **证明**：`_PATH_PARAM_RE = re.compile(r"\{([a-zA-Z0-9_.-]+)\}")` 全局替换所有 `{param}` 为 `str(variables.get(param, "1"))`，彻底消除了向目标服务发送 `%7Bid%7D` 的历史 Bug。

### I4. 写穿缓存与磁盘持久化等价（Cache-Disk Equivalence）
- **规约**：对任意线程安全 CRUD 操作序列 $\sigma$，`OpsStore(dir)` 内存状态与重新加载 `OpsStore(dir)` 的持久化状态完全同构；若原子写盘 `_write_list` 抛出 `OSError`，内存状态保持修改前快照不变。
- **反例发现与修复**：初版在 `update_service` / `delete_service` / `save_execution` 等方法中先修改 `self._services` 再调 `_write_list`，若写盘失败会导致内存与磁盘分叉。现改为**先构建新不可变字典/列表并成功落盘 `_write_list` 后，再替换引用**（Write-Through Copy-on-Write）。

### I5. 故障状态机可达性安全（Incident FSM Safety）
- **规约**：$\forall s, t \in \text{IncidentStatus},\ \text{assert\_incident\_transition}(s, t)$ 仅在 $(s, t) \in \delta$ 时放行，否则抛 `ValueError`，系统不会进入未定义中间态。

### I6. 契约漂移对比集合对称性与自反性（Diff Symmetry & Reflexivity）
- **规约**：
  1. 自反性：$\text{diff}(A, A).\text{has\_drift} = \bot$；
  2. 对称性：$\text{diff}(A, B).\text{added} = \text{diff}(B, A).\text{removed}$。
- **证明**：将操作列表映射为集合 $S_A, S_B \subseteq \text{Method} \times \text{Path}$，$\text{added} = \text{sort}(S_B \setminus S_A)$，$\text{removed} = \text{sort}(S_A \setminus S_B)$，由集合差对称性得证。

### I7. 遥测故障边界收敛（Fail-Closed Boundary）
- **规约**：`ProactiveMonitor.check_schema_drift` 在目标服务未启动、超时或返回非法 YAML 时，必抛出 `ValueError`（HTTP 映射为 400），绝不泄露 500 `internal_error`。

### I8. 路径穿越防御（Path Containment）
- **规约**：`validate_compose_path(ws, rel)` 返回的规范路径 $p$ 必满足 $p.\text{is\_relative\_to}(\text{ws.resolve}())$。

### I9. 凭据零明文泄漏（Secret Non-Interference）
- **规约**：$\forall s\ (|s| \ge 12),\ s \notin \text{\_mask\_key}(s) \land s \notin \text{\_redact}(\text{msg}, [s])$。

### I10. EventStore 终态吸收与哈希链防篡改（Terminal Absorption & Hash-Chain Integrity）
- **规约**：一旦 `run_id` 进入 `RUN_TERMINAL`，后续任意事件均被重写为 `RUN_TRANSITION_REJECTED`；任意篡改 SQLite 事件载荷均触发 `TamperedHistoryError`。
