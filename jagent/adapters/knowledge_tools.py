"""JAgent · knowledge.read 工具（M7，W5）：读当前绑定环境的知识档案。

语义边界（与工具家族对齐，域.动词）：

* ``fs.read`` = **工作区普通文件**读取（路径围栏）；
* ``shell.exec`` = 命令执行（修改面入口，恒 gated）；
* ``http.read`` / ``http.write`` = 对**被测系统**发请求；
* ``knowledge.read``（本工具）= 读**被测环境知识档案**（数据根 knowledge/，
  锁死该目录；只读、NONE 免批）。它不是通用文件读取器，也不是搜索引擎。

先索引后章节（按需加载，教材第 5 篇）：无参返回索引页，``{"file": ...}`` 返回
章节内容。调用时触发该环境知识投影的**再物化**（写自己的档案文件——投影产物，
非真相回写），保证 agent 读到的档案始终新鲜。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..contracts import (
    Idempotency,
    PostconditionSpec,
    Provenance,
    RedactRules,
    SideEffect,
    ToolResult,
    ToolSpec,
)
from ..environments import resolve_active
from ..harness.registry import ToolBundle
from ..knowledge import read_chapter, read_index, update_env

#: 章节文件名的入参白名单（与 knowledge.CHAPTER_NAME_RE 一致，双保险）。
_FILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)*\.md$")

_KNOWLEDGE_READ_SPEC = ToolSpec(
    name="knowledge.read",
    version="1",
    args_schema={
        "type": "object",
        "properties": {
            "file": {
                "type": "string",
                "description": "chapter filename (e.g. 'post-users.md'); omit to read the index page",
            },
        },
    },
    side_effect=SideEffect.NONE,
    idempotency=Idempotency.NATURAL,
    error_codes=("invalid_args", "not_found"),
    timeout_s=10.0,
    readonly=True,
    description=(
        "Read the knowledge archive of the currently bound environment: one index page of "
        "interface brief descriptions plus per-interface chapters (description, assertions, "
        "probe summary). Omit 'file' to read the index; pass a chapter filename to read that "
        "chapter. Reading re-materializes the archive from the event log first, so the "
        "content is always fresh. Not a general file reader (that is fs.read) and not a "
        "search engine."
    ),
    observations=("ok", "content"),
    observation_provenance={"ok": Provenance.SELF_REPORTED, "content": Provenance.DATA},
    postconditions=(PostconditionSpec("observation_present", {"name": "content"}),),
)


class KnowledgeReader:
    """知识读取器：装配期注入事件源（store.read），调用时再物化 + 读取。"""

    def __init__(
        self,
        *,
        root: Any,
        redact_rules: RedactRules,
        load_events: Callable[[], Any],
    ) -> None:
        self.root = root
        self.redact_rules = redact_rules
        self.load_events = load_events


def knowledge_read_bundle(reader: KnowledgeReader) -> ToolBundle:
    """knowledge.read 的不可变注册数据（装配期构造；重物化在调用时发生）。"""

    def run(args: dict[str, Any], workspace: Any, timeout: float) -> ToolResult:
        file = args.get("file")
        if file is not None and (not isinstance(file, str) or not _FILE_NAME_RE.match(file)):
            return ToolResult(
                ok=False,
                error_code="invalid_args",
                error_message="file 必须是知识档案里的章节文件名（如 post-users.md）；路径与后缀受白名单限制。",
            )
        resolved = resolve_active(reader.root)
        if resolved is None:
            return ToolResult(
                ok=False,
                error_code="not_found",
                error_message="未绑定被测环境：先创建并激活环境；探索之后知识档案会建立。",
            )
        update_env(reader.root, reader.load_events(), resolved.env_id, reader.redact_rules)
        content = (
            read_chapter(reader.root, resolved.env_id, file)
            if file is not None
            else read_index(reader.root, resolved.env_id)
        )
        if content is None:
            if file is not None:
                return ToolResult(
                    ok=False,
                    error_code="not_found",
                    error_message=f"知识档案里没有章节 {file}；先读索引看看有哪些接口。",
                )
            return ToolResult(
                ok=False,
                error_code="not_found",
                error_message="该环境还没有知识档案：探索一次后它会自动建立。",
            )
        return ToolResult(ok=True, data={"content": content, "env_id": resolved.env_id, "file": file or "index.md"})

    return ToolBundle(_KNOWLEDGE_READ_SPEC, run)
