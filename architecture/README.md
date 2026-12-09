# Architecture Index

> **当前运行实现：V8。** V9 仍在设计/重构，尚未落地。
> **V9 入口：[`v9/README.md`](v9/README.md)。**

## 文档地图

| 文档 | 状态 | 用途 |
|---|---|---|
| [`v9/README.md`](v9/README.md) | 入口 | 方向、阅读顺序、权威优先级 |
| [`v9/decisions.md`](v9/decisions.md) | 权威 | 已锁定决策与后置触发条件 |
| [`v9/s1.md`](v9/s1.md) | 权威 | S1 任务书与验收 |
| [`v9/lite.md`](v9/lite.md) | 当前实现架构 | Harness/App/Adapter 接口、数据、边界 |
| [`v9/ai-playbook.md`](v9/ai-playbook.md) | 行为约束 | AI 如何读文档、写代码、避免幻觉 |
| [`v9/glossary.md`](v9/glossary.md) | 术语 | 统一语言 |
| [`v9/target-state.md`](v9/target-state.md) | 参考 | 1–3 年目标态；**不是 S1** |

## 外部参考

- [`../docs/Agent Roadmap/`](../docs/Agent%20Roadmap/)：Roadmap 哲学与模式（教材，不是规范）。
- [`../docs/jagent-v8-constitution.md`](../docs/jagent-v8-constitution.md)：V8 历史约束，不是 V9 规范。
- [`../docs/jagent-v8-architecture.md`](../docs/jagent-v8-architecture.md)：V8 运行实现，V9 只读参考。

## 规则

1. 读 V9 文档先看 [`v9/README.md`](v9/README.md)。
2. 冲突按 [`v9/decisions.md`](v9/decisions.md) 裁决。
3. 不在 S1 范围的能力，只留接口，不实现。
4. 代码与文档同 commit；偏离必须记 `D-V9-xxx`。
