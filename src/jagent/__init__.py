"""JAgent · PES 三段式 Agent 后端。

一次请求 = Planning（LLM 拆任务）→ Execute（框架确定性执行）→ Summarize（LLM 收口并写回）。
全部代码在 `jagent.pes` 一个包里：内核（contracts/config/ports/llm_text/logsupport/model）、
执行面（harness/）、外部适配（adapters/）、编排（pipeline/planning/execute/summarize/…）。

启动：`python -m jagent.pes`
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.2.0"
