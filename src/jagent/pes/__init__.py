"""JAgent PES 编排层（D-PES-001..015）。

三段式：Planning → Execute → Summarize。一次请求一次三段式，请求内不迭代。

对外只暴露 `wiring.build_pes(root)` 与 PES 服务；`harness/` 是执行面，不认识本包。
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "2.0.0"
