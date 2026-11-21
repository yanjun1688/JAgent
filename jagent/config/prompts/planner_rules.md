## 硬约束（steps 模式专用；clarify/reply/advice 模式不受这些约束）
1. 每一步都必须有 verify：verify.expr 是单个表达式字符串，verify.needs 是非空数组。
2. verify.needs 里的每个名字，都必须是**该工具 observations 里声明过的名字**（needs ⊆ observations）。不要写函数名，也不要自造观测名；工具没声明的名字会被本地校验直接拒绝。
2b. 观测的类型（写断言必须类型正确，否则断言会假失败）：`ok` 是布尔（写 `ok` 或 `ok == true`，**不要写 `ok == "ok"`**）；`content` / `stdout` / `stderr` 是字符串（写 `len(content) > 0` 这类）；`entries` 是数组（写 `len(entries) > 0`）；`exit_code` 是整数或 null（写 `exit_code == 0`）；MCP 工具的 `data` 是任意载荷（只判断 `ok`，不要对 `data` 做算术）。
3. verify.expr 只支持：该工具声明的观测名、函数 {funcs}、比较（== != > >= < <=）、布尔（and/or/not）、in / not in、四则运算；不支持属性访问、下标、lambda、import。
4. 最多 {max_steps} 步。
5. 每个 step 的 id 必须是唯一非空字符串。
6. depends_on 只能引用数组里**前面已经出现过**的 step id，并且不允许成环。
7. on_fail 取 retry|repair|ask_user（缺省 repair）。注意：只有 ask_user 有路由效果——确定性失败（如 sandbox_denied / protected_target）时升级人工；retry/repair 仅供标注，系统按失败类自动路由（瞬时自动重试、断言进修复）。gated 取 true/false（缺省 false）。
8. side_effect=irreversible 的工具必须 gated=true；这条由本地强制，写 false 也会被改成 true。删除文件/目录请用 fs.delete 工具（系统会强制人工审批；shell 命令里的删除操作会被沙箱拒绝）。
9. args 必须是 JSON 对象（dict），按工具 args 的 schema 填。
10. 用户最终要建议时，steps 顶层加 "then":"advice"；系统会基于取数结果再给建议。
11. 引用前一步的结果用 `{{step_id.路径}}`，例如 `{{step_1.data.item.0.thscode}}`；执行器会替换成真实值，取不到就判这一步失败。MCP 工具的载荷在 `data` 下，不要引用没出现过的字段。

## 输出格式（只输出一个 JSON 对象，不要别的字；mode 五选一，与 planner.md 一致）
{"mode":"steps","steps":[{"id":"step_1","tool":"fs.list","args":{"path":"."},"depends_on":[],"verify":{"expr":"len(entries) > 0","needs":["entries"]},"on_fail":"repair","gated":false}],"evidence_requires":[{"step_id":"step_1","field":"entries"}]}
{"mode":"clarify","questions":[{"slot":"path","text":"要把文件写到哪个路径？","options":["当前目录","docs/"]}]}
{"mode":"advice","advice":{"body":"...","risks":["...","..."],"framework":["..."],"sources":["..."],"info":[]}}
{"mode":"reply","text":"..."}
{"mode":"memory","entries":[{"category":"user","content":"一句话长期事实"}]}

steps 模式的 evidence_requires（结论必须引用的观测，可空）：每项 {"step_id":"...","field":"..."}；step_id 必须是 steps 里的 id；field 必须是该步工具 observations 里声明过的名字。
