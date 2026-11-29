"""JAgent · 知识档案投影（M7，W5，v5 设计——教材第 5 篇"文件系统即记忆"对齐）。

知识 = 数据根 markdown 文件（人可读、模型可读、Git 友好），**索引与内容分离、
按需加载**（纸质书籍索引方式，用户裁决）：每环境一本书，索引页一行一条接口
简要描述，一章 = 一个单接口（描述 + 断言 + 探测摘要一行）。

* **纯投影**：``update_env`` 全量重物化一个环境的书（事件流只读、零模型、幂等）；
  删除 knowledge/ 不影响真相（I1，验收测试钉住）。
* **描述权威在章节文件**（人工编辑 > 标准业务表达 > 机械推导）——索引是派生物，
  由各章描述行汇总；人改描述 = 改章节文件，索引自动重排（D-065 memory.md
  "唯一格式契约 + 往返不变量"先例，手写行在重建中原样保留）。
* **断言**（用户裁决 A）：标准实体可选 ``path`` 字段关联接口，active 标准自动
  引用进章节"断言"节；人工手写断言行原样保留。
* **脱敏**：入文件前过 M3 唯一实现（规则演进 → 重建即生效）。
* **失败探测也是资产知识**：404/500 与 200 一样入档（章节记最近状态）。
* 已知边界：历史 run（W1–W4）观测无 ``env_id``，不归档（诚实优于猜测）；
  索引词条只覆盖生成章节，人工手加章节以标题行进索引但差集不计（无词条）。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import event_parts
from .logsupport import redact_personal
from .standards import load_standards

KNOWLEDGE_DIR = "knowledge"
_INDEX_FILE = "index.md"

#: 合法的 HTTP 方法（章节只收这些方法的观测）。
_METHODS = ("GET", "HEAD", "OPTIONS", "POST", "PUT", "DELETE", "PATCH")

#: 章节文件名的白名单形状（防路径逃逸；skills/environments 同纪律）。
CHAPTER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)*\.md$")

_MARKDOWN_SUFFIX = ".md"


class KnowledgeError(RuntimeError):
    """知识档案投影失败（管理面操作，消息给人读）。"""


def chapter_filename(method: str, path: str) -> str:
    """``(方法, 路径)`` → 确定性章节文件名（页码 = 定位符）。"""
    raw = (path or "/").strip("/")
    raw = raw.replace("{", "").replace("}", "")
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-") or "root"
    return f"{method.lower()}-{slug}.md"


def knowledge_root(root: str | Path, env_id: str) -> Path:
    """某环境知识书的目录；env_id 形状非法即拒（防路径逃逸）。"""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", env_id):
        raise KnowledgeError(f"env_id 不合规：{env_id!r}")
    return Path(root) / KNOWLEDGE_DIR / env_id


def update_env(root: str | Path, events: Any, env_id: str, redact_rules: Any) -> None:
    """全量重物化一个环境的书：从完整事件历史重算章节 + 重排索引。

    人工痕迹（描述行 / 手写断言行）从既有章节解析后原样保留——文件即权威。
    """
    directory = knowledge_root(root, env_id)
    probes = _probe_facts(events, env_id)
    if not probes:
        return  # 零探测 = 未建档：不落任何文件（读侧如实报 not_found，不假装有知识）
    directory.mkdir(parents=True, exist_ok=True)

    for (method, path), stats in sorted(probes.items()):
        filename = chapter_filename(method, path)
        existing = _read_text(directory / filename)
        manual = _parse_chapter(existing) if existing is not None else _ChapterManual(description="", assertions=())
        description = (
            manual.description or _standard_description(root, path, env_id) or _mechanical_description(method, path)
        )
        assertion_lines = [
            *manual.assertions,
            *_standard_assertion_lines(root, path, env_id),
        ]
        unique_lines: list[str] = []
        seen: set[str] = set()
        for line in assertion_lines:
            if line not in seen:
                seen.add(line)
                unique_lines.append(line)
        content = _serialize_chapter(
            title=f"{description}（{method} {path}）",
            description=description,
            assertions=unique_lines,
            probe=stats,
            redact_rules=redact_rules,
        )
        (directory / filename).write_text(content, encoding="utf-8")

    (directory / _INDEX_FILE).write_text(_build_index(directory), encoding="utf-8")


def read_index(root: str | Path, env_id: str) -> str | None:
    """读索引页；没有书返回 None。"""
    return _read_text(knowledge_root(root, env_id) / _INDEX_FILE)


def read_chapter(root: str | Path, env_id: str, filename: str) -> str | None:
    """读一个章节文件；名字不在白名单或不存在返回 None（调用方决定错误语义）。"""
    if not CHAPTER_NAME_RE.match(filename):
        return None
    directory = knowledge_root(root, env_id)
    target = directory / filename
    if directory.resolve() not in target.resolve().parents:
        return None
    return _read_text(target)


def list_chapters(root: str | Path, env_id: str) -> tuple[str, ...]:
    """书里全部章节文件名（索引除外，按名排序）。"""
    directory = knowledge_root(root, env_id)
    if not directory.is_dir():
        return ()
    return tuple(
        entry.name
        for entry in sorted(directory.iterdir(), key=lambda item: item.name)
        if entry.is_file() and entry.suffix == _MARKDOWN_SUFFIX and entry.name != _INDEX_FILE
    )


def coverage(root: str | Path, env_id: str, events: Any) -> dict[str, list[str]]:
    """覆盖差集（机械三份）：已知（索引词条）/ 本次触及 / 未探索 = 已知 - 触及。

    文案契约：这是"**已知路径中本次未触及**"，不是"资产全集"——真资产清单
    （OpenAPI/人工录入）属二阶段，此处不冒充诚实。
    """
    touched: set[str] = set()
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished":
            continue
        observations = dict(payload.get("observations") or {})
        if observations.get("env_id") != env_id:
            continue
        method = str(observations.get("method", "")).upper()
        path = str(observations.get("path", ""))
        if method in _METHODS and path.startswith("/"):
            touched.add(f"{method} {path}")
    known: set[str] = set()
    index = read_index(root, env_id)
    if index:
        for line in index.splitlines():
            matched = re.match(r"^- ([A-Z]+) (\S+) ", line)
            if matched:
                known.add(f"{matched.group(1)} {matched.group(2)}")
    return {
        "known": sorted(known),
        "touched": sorted(touched),
        "unexplored": sorted(known - touched),
    }


# --------------------------------------------------------------------------- #
# 内部：探测事实采集
# --------------------------------------------------------------------------- #


def _probe_facts(events: Any, env_id: str) -> dict[tuple[str, str], dict[str, Any]]:
    """该环境的全部 http 探测事实：``(方法, 路径) → 最近状态 / 次数 / 最近时间``。"""
    probes: dict[tuple[str, str], dict[str, Any]] = {}
    for event in events:
        event_type, payload = event_parts(event)
        if event_type != "step.finished":
            continue
        observations = dict(payload.get("observations") or {})
        if observations.get("env_id") != env_id:
            continue  # 历史 run（无 env_id）不归档——诚实优于猜测
        method = str(observations.get("method", "")).upper()
        path = str(observations.get("path", ""))
        if method not in _METHODS or not path.startswith("/"):
            continue
        key = (method, path)
        stats = probes.setdefault(key, {"status": "", "count": 0, "last_at": ""})
        stats["count"] += 1
        stats["status"] = str(observations.get("status", stats["status"]))
        stats["last_at"] = _fmt_at(event)
    return probes


def _fmt_at(event: Any) -> str:
    at = getattr(event, "at", None)
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return ""
    return time.strftime("%Y-%m-%d", time.gmtime(at))


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# 章节格式契约（唯一序列化 + 解析；D-065 往返不变量纪律）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _ChapterManual:
    """从既有章节解析出的人工痕迹：重建时原样保留（文件即权威）。"""

    description: str
    assertions: tuple[str, ...]


def _serialize_chapter(
    *,
    title: str,
    description: str,
    assertions: list[str],
    probe: dict[str, Any],
    redact_rules: Any,
) -> str:
    """章节的唯一写出形状；全文过 M3 脱敏兜底（凭据/PII 不入档案文件）。"""
    lines = [f"# {title}", "", f"描述：{description}", ""]
    if assertions:
        lines += ["断言：", *[f"- {line}" for line in assertions], ""]
    last = probe.get("last_at") or "—"
    lines.append(f"探测：最近 {probe.get('status') or '—'} · {last} · 共 {probe.get('count', 0)} 次")
    text = "\n".join(lines) + "\n"
    return str(redact_personal(text, redact_rules))


def _parse_chapter(text: str) -> _ChapterManual:
    """从章节文本解析人工痕迹；任何形状都不抛穿（人写的文件允许自由格式）。

    描述 = 第一个 ``描述：`` 行的剩余部分；断言 = ``断言：`` 之后、空行或
    ``探测：`` 之前的 ``- `` 行。解析不到就返回空痕迹（重建按机械描述走）。
    """
    description = ""
    assertions: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("描述："):
            description = stripped[len("描述：") :].strip()
        elif stripped.startswith("探测："):
            break  # 探测行之后是投影生成的摘要，不再是人工内容
        elif stripped.startswith("- "):
            # 宽容规则：探测之前的任意条目行都是断言——人手写常不带"断言："节头
            assertions.append(stripped[2:].strip())
    return _ChapterManual(description=description, assertions=tuple(assertions))


# --------------------------------------------------------------------------- #
# 描述三级来源与索引派生
# --------------------------------------------------------------------------- #


def _standard_description(root: str | Path, path: str, env_id: str) -> str:
    """该 path 关联的 active 标准里，取第一条业务表达（用户确认过的人话）。"""
    for record in load_standards(root).valid:
        if record.status == "active" and record.path == path and record.env_id == env_id:
            return str(record.business)
    return ""


def _standard_assertion_lines(root: str | Path, path: str, env_id: str) -> list[str]:
    """该 path 关联的 active 标准 → 断言行（``[standard_id] 业务表达``）。"""
    lines: list[str] = []
    for record in load_standards(root).valid:
        if record.status == "active" and record.path == path and record.env_id == env_id:
            lines.append(f"[{record.standard_id}] {record.business}")
    return lines


def _mechanical_description(method: str, path: str) -> str:
    """机械推导的兜底描述：保证零状态不空白（人随时可改章节文件覆盖它）。"""
    resource = path.strip("/").split("/")[0] if path.strip("/") else "根路径"
    verbs = {"GET": "查询", "POST": "创建/提交", "PUT": "更新", "DELETE": "删除", "PATCH": "局部更新"}
    return f"{resource} 资源的 {verbs.get(method, method)}接口"


def _build_index(directory: Path) -> str:
    """索引页 = 全部章节的描述行汇总（派生物，不承载人工编辑）。"""
    lines = ["# 接口索引", ""]
    entries: list[str] = []
    for filename in sorted(
        (
            entry.name
            for entry in directory.iterdir()
            if entry.is_file() and entry.suffix == _MARKDOWN_SUFFIX and entry.name != _INDEX_FILE
        ),
    ):
        text = _read_text(directory / filename)
        if text is None:
            continue
        title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), filename)
        description = next(
            (line.strip()[len("描述：") :].strip() for line in text.splitlines() if line.strip().startswith("描述：")),
            "",
        )
        matched = re.search(r"（([A-Z]+) (\S+)）", title)
        probe = re.search(r"探测：最近 (\S+) · ", text)
        last_status = probe.group(1) if probe else "—"
        if matched:
            entries.append(
                f"- {matched.group(1)} {matched.group(2)} — {description or title}（最近 {last_status}） → {filename}"
            )
        else:
            entries.append(f"- {description or title} → {filename}")
    if not entries:
        lines.append("（暂无章节：探索一次后，接口档案会在这里建立。）")
    else:
        lines += entries + ["", f"生成时间：{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}"]
    return "\n".join(lines) + "\n"
