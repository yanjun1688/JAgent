# legacy/v8 · 停止维护的 V8 快照

这里是 JAgent **V8**（plan-first 单轮编排 + advice 路径）的源码与测试快照。
保留它只为一件事：**查历史实现**。

## 它不能直接运行

V8 与 PES 共享的内核（`contracts` / `harness/*` / `adapters/mcp` 等）已经移到
`src/jagent/`，本目录里的相对 import（`from ..contracts import …`）指向的是
`legacy.v8.jagent.*` 这个不存在的包，**因此本目录不可 import、不可启动、不参与任何门禁**。

要跑 V8，用 git 历史里的快照（本目录就是它的副本），不要在 `src/` 上强行拼回去。

## 为什么归档而不是删除

- V8 的事件词汇、状态机、审批语义、沙箱规则是被 PES 直接复用的**行为参考**；
- 里面沉淀了若干踩坑结论（终态吸收、幂等 token、脱敏、plan-first 的耦合扩散）；
- 需要回答"当初为什么这么设计"时，代码比文档可靠。

## 内容

```text
v8/jagent/
├─ app/            session（turn 驱动）+ runner（单轮执行环，含已废弃的 replan）
├─ api/            create_app（33 路由）+ __main__
├─ agent/          router / llm_router / llm_planner / planning/ / propose / delivery / summarize
├─ harness/        repair / reconcile / report / human / plancheck / fingerprint / observability / ownership
├─ adapters/       http_tools / knowledge_tools
├─ *.py            wiring / flow / timeline / console / audit / metrics / evaluation / export / …
v8/tests/          V8 的全量测试（1,074 个用例）
v8/scripts/        V8 专用脚本（eval runner、kernel demo、intake 客户端等）
```

## 不要再做的事

- 不要把本目录重新加进 `pyproject.toml` 的 ruff / mypy / pytest 范围；
- 不要在新代码里 import `legacy.*`；
- 不要以本目录的代码为准去改 `src/jagent/` —— 它冻结在 V8 的最后一版。
