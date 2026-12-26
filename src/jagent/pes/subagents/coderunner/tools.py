"""CodeRunner 沙箱原生 Function Calling 工具定义（OpenAI chat/completions tools 格式）。"""

from __future__ import annotations

from typing import Any

CODERUNNER_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出当前沙箱工作区内的全部相对文件路径。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取沙箱内的文本文件内容（例如 inputs/inputs.json、工作区快照文件或已编写的脚本）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "沙箱内相对路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在沙箱内创建或覆盖文本文件（不可写入 inputs/ 或 outputs/ 保留目录外越权路径）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "沙箱内相对路径"},
                    "content": {"type": "string", "description": "完整文件内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": (
                "在隔离沙箱中运行 Python 脚本。若提供 code，会先写入 script_path 再执行；"
                "简单单步任务可设 final=true 在 exit_code==0 后直接完成。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "script_path": {"type": "string", "description": "待运行的 Python 脚本相对路径"},
                    "code": {"type": "string", "description": "可选：若提供则先写入该脚本内容再运行"},
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：传给脚本的命令行参数列表",
                    },
                    "final": {"type": "boolean", "description": "可选：脚本成功(exit_code==0)后直接收口"},
                    "answer": {"type": "string", "description": "可选：final=true 时的最终结论"},
                },
                "required": ["script_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "在最近一次 run_python 已成功（exit_code==0 且未超时）后显式结束任务并汇报结论。",
            "parameters": {
                "type": "object",
                "properties": {
                    "answer": {"type": "string", "description": "给调用方的最终结论摘要"},
                },
                "required": ["answer"],
            },
        },
    },
)
