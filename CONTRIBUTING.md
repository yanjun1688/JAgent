# 贡献指南

## 环境

```bash
uv sync
uv pip install -e . --no-deps     # src 布局：让 `python -m jagent.pes` 找到包
cp .env.example .env
```

## 门禁（全部必过）

```bash
uv run pytest tests -q
uv run ruff check src tests scripts
uv run ruff format --check src/jagent
uv run mypy src/jagent
uv run python scripts/check_craftsmanship.py
```

pre-commit 会自动跑同一组检查。**不要用 `--no-verify` 绕过。**

## 改动的落点

只改 `src/jagent/pes/`。`docs/` 放设计与审查文档，`tests/v9/` 放回归。

- **加事件**：`pes/contracts.py`（枚举 + `REQUIRED_FIELDS`）+ `pes/projection.py`（投影）。
  少了投影，`tests/v9/test_contracts_conformance.py` 会红。
- **加能力**：优先加 Provider 或 `data/pes/providers/<n>/capabilities.toml`，不要改内核。
- **加端点**：`pes/wiring.py`，并同步 README §5 的接口表。
- **改判定语义**（状态机 / 承诺策略 / 不变量）：先出计划再动手，并同步文档。

## 提交

- 一个提交一件事；消息用 `type(scope): why`；
- 涉及事件词表或不变量的改动，附带测试证据；
- 多个 Agent 会话并行时，一个会话一个 `git worktree`、一份 `JAGENT_DATA_DIR`、一个端口，避免互相覆盖。

## 禁止

- 用改断言、删测试、放宽守卫的方式让门禁变绿；
- 把 V8 的语义（advice 路径、无界 replan、`plan.amended`）重新引入；
- 在 `executing` 阶段让模型决定下一步。
