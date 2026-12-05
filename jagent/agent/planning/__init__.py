"""Planner 的内部模块（模块化单体）。

``LLMPlanner`` 仍是唯一运行时组件；这里只把它的职责拆成几个小的、纯的、
可单测的模块，避免 1200 行的 God Object。包内模块只依赖 contracts /
plancheck / llm_text，不反向依赖 agent 运行时。
"""
