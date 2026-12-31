"""DSH 驱动的自然语言 AI Copilot：业务工具注册表与有界 ReAct 调度引擎。"""

from .engine import CopilotEngine
from .spec import ToolSpec
from .tools import CopilotToolRegistry, build_default_registry

__all__ = [
    "CopilotEngine",
    "CopilotToolRegistry",
    "ToolSpec",
    "build_default_registry",
]
