"""跨步引用的唯一实现：语法、节点视图、路径解析。

第一性原理：一个引用 = `step_id` + 路径段序列；解析是在「节点图」上走。
节点有两种视图——真实值（`ValueNode`）与声明结构（`SchemaNode`）——算法共用，
差别只在失败策略：

- `STRICT`（阶段二绑定）：必须产出一个值，任何不确定都是错误（带候选）；
- `MONOTONE`（阶段一校验）：只拒「确定不可能」，不确定一律放行。

计划期把 schema 当**合同**（`X1`）：非空 `properties` 视为该层全集。因此本模块
刻意不读 `additionalProperties` / `patternProperties` / `$ref`：空或缺失的
`properties` 一律视为「不透明、放行」，只有显式列出的键才参与「缺失即拒」。
这是口径，不是遗漏；若将来改为严格 JSON Schema 语义，只需换 `SchemaNode.closed`
的判定，不动遍历。

严格度是**策略**而非语言：`SchemaNode.closed()`（缺失键是否即拒）与
`reference_check._prediction_issues()`（容器↔标量预测）是仅有的两个放宽点；
按模型放宽只动这两处，绝不往遍历里加特例。

本模块是纯函数层：不 import `pes` 里的任何其它模块（避免 planning/执行互相反向依赖）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterator, Protocol, runtime_checkable

#: 引用语法（唯一实现）；`{{step.path}}`，step 必须存在、path 至少一段。
REFERENCE_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\.([^{}]+?)\s*\}\}")

#: 路径段：裸名字、数字下标（也接受 `.-1`）、引号字符串键（如 `['a.b']`）。
_INDEX = re.compile(r"-?\d+")
_QUOTE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"'}

_STRUCTURAL = frozenset({"object", "array"})
_SCALARS = frozenset({"string", "integer", "number", "boolean", "null"})


def schema_type_names(raw: object) -> tuple[str, ...]:
    """归一 JSON Schema 的 ``type``：单名或联合列表，保留声明顺序并去重。"""
    items: Sequence[object] = (raw,) if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else ()
    names: list[str] = []
    for item in items:
        if isinstance(item, str) and item and item not in names:
            names.append(item)
    return tuple(names)


@dataclass(frozen=True)
class Reference:
    """解析后的引用：步骤 id + 路径段（段保留 `"0"` 这类字符串，先按键再按下标）。"""

    step_id: str
    segments: tuple[str, ...]

    @property
    def text(self) -> str:
        """规范文本（`{{step.path}}`），用于诊断消息。"""
        return "{{" + self.step_id + "".join(_render_segment(item) for item in self.segments) + "}}"


@dataclass(frozen=True)
class ReferenceMatch:
    """一次文本命中的引用及其 span（executor 需要 span 做整串/嵌入替换）。"""

    reference: Reference
    text: str
    start: int
    end: int


class ReferencePathError(ValueError):
    """路径解析失败的唯一诊断；各使用侧只负责把自己的文案渲染出来。"""

    def __init__(
        self,
        code: str,
        path: str,
        *,
        segment: str = "",
        available: Sequence[str] = (),
        candidates: Sequence[str] = (),
        kind: str = "",
        index: int | None = None,
        length: int | None = None,
    ) -> None:
        self.code = code
        self.path = path
        self.segment = segment
        self.available = tuple(available)
        self.candidates = tuple(candidates)
        self.kind = kind
        self.index = index
        self.length = length
        super().__init__(f"{code}: {path}")


class Policy(Enum):
    """失败策略；节点形态（值/schema）由适配器决定，不在这里分叉。"""

    STRICT = "strict"
    MONOTONE = "monotone"


# --------------------------------------------------------------------------- #
# 语法
# --------------------------------------------------------------------------- #
def _render_segment(segment: str) -> str:
    """规范渲染：可裸写的保持点号段；带点/引号/括号等键使用 JSON 字符串下标。"""
    if segment and segment == segment.strip() and not any(char in segment for char in ".[]'\""):
        return f".{segment}"
    return f"[{json.dumps(segment, ensure_ascii=False)}]"


def _read_quoted(path: str, start: int) -> tuple[str, int]:
    quote = path[start]
    index = start + 1
    chars: list[str] = []
    while index < len(path):
        char = path[index]
        if char == quote:
            return "".join(chars), index + 1
        if char == "\\":
            index += 1
            if index >= len(path):
                raise ReferencePathError("invalid_syntax", path)
            if path[index] == "u" and index + 4 < len(path):
                hex_part = path[index + 1 : index + 5]
                try:
                    chars.append(chr(int(hex_part, 16)))
                    index += 5
                    continue
                except ValueError:
                    pass
            chars.append(_QUOTE_ESCAPES.get(path[index], path[index]))
            index += 1
            continue
        chars.append(char)
        index += 1
    raise ReferencePathError("invalid_syntax", path)


def _read_bracket(path: str, start: int) -> tuple[str, int]:
    index = start + 1
    while index < len(path) and path[index].isspace():
        index += 1
    if index < len(path) and path[index] in ("'", '"'):
        segment, index = _read_quoted(path, index)
    else:
        segment_start = index
        while index < len(path) and path[index] != "]":
            if path[index] in ("[", "'", '"'):
                raise ReferencePathError("invalid_syntax", path)
            index += 1
        segment = path[segment_start:index].strip()
        if not segment:
            raise ReferencePathError("invalid_syntax", path)
    while index < len(path) and path[index].isspace():
        index += 1
    if index >= len(path) or path[index] != "]":
        raise ReferencePathError("invalid_syntax", path)
    return segment, index + 1


def _read_plain(path: str, start: int) -> tuple[str, int]:
    index = start
    while index < len(path) and path[index] not in ".[]'\"":
        index += 1
    return path[start:index].strip(), index


def _segments(path: str) -> tuple[str, ...]:
    segments: list[str] = []
    index = 0
    while index < len(path):
        char = path[index]
        if char.isspace() or char == ".":
            index += 1
            continue
        if char == "]":
            raise ReferencePathError("invalid_syntax", path)
        if char == "[":
            segment, index = _read_bracket(path, index)
            segments.append(segment)
            continue
        if char in ("'", '"'):
            segment, index = _read_quoted(path, index)
            segments.append(segment)
            continue
        segment, index = _read_plain(path, index)
        if segment:
            segments.append(segment)
    return tuple(segments)


def parse_reference(text: str) -> Reference:
    """`t1.data.item[-1].x` 或 `{{t1.data.item[-1].x}}` → Reference。"""
    raw = (text or "").strip()
    if raw.startswith("{{") and raw.endswith("}}"):
        raw = raw[2:-2].strip()
    step_id, dot, path = raw.partition(".")
    segments = _segments(path)
    if not step_id or not dot or not segments:
        raise ReferencePathError("empty_reference", raw)
    return Reference(step_id=step_id, segments=segments)


def split_reference(text: str) -> list[str]:
    """兼容旧接口：`[step_id, *segments]`。"""
    reference = parse_reference(text)
    return [reference.step_id, *reference.segments]


def _scan_references(text: str) -> tuple[list[ReferenceMatch], list[tuple[str, ReferencePathError]]]:
    matches: list[ReferenceMatch] = []
    errors: list[tuple[str, ReferencePathError]] = []
    for match in REFERENCE_PATTERN.finditer(text or ""):
        try:
            segments = _segments(match.group(2))
        except ReferencePathError as problem:
            errors.append((match.group(0), problem))
            continue
        if not segments:
            continue
        matches.append(
            ReferenceMatch(
                reference=Reference(step_id=match.group(1), segments=segments),
                text=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )
    return matches, errors


def find_references(text: str) -> list[ReferenceMatch]:
    """找出文本里所有合法引用（带 span）；语法只有 `REFERENCE_PATTERN` 一份。"""
    return _scan_references(text)[0]


def referenced_keys(value: Any) -> set[str]:
    """参数（任意嵌套）里被引用的步骤 id 集合；冻结时用来补依赖。"""
    if isinstance(value, str):
        return {match.reference.step_id for match in find_references(value)}
    if isinstance(value, Mapping):
        return {key for item in value.values() for key in referenced_keys(item)}
    if isinstance(value, (list, tuple)):
        return {key for item in value for key in referenced_keys(item)}
    return set()


def iter_references(value: Any) -> Iterator[Reference]:
    """参数（任意嵌套）里的全部引用，按出现顺序。"""
    if isinstance(value, str):
        for match in find_references(value):
            yield match.reference
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from iter_references(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_references(item)


def iter_reference_errors(value: Any) -> Iterator[tuple[str, ReferencePathError]]:
    """递归找出“长得像引用但语法非法”的占位符，供阶段一拒绝。"""
    if isinstance(value, str):
        yield from _scan_references(value)[1]
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from iter_reference_errors(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_reference_errors(item)


# --------------------------------------------------------------------------- #
# 节点视图
# --------------------------------------------------------------------------- #
@runtime_checkable
class Node(Protocol):
    """遍历只依赖这组问题；「值」与「schema」都实现它。"""

    def kinds(self) -> frozenset[str]:
        """`object` / `array` / `scalar` / `unknown` 的子集。"""

    def dynamic(self) -> bool:
        """True = 真实值（可枚举元素、可检查越界）；False = 声明结构。"""

    def closed(self) -> bool:
        """对象是否封闭（合同模式：非空 properties 即封闭）。"""

    def properties(self) -> Mapping[str, Node] | None:
        """对象属性；`None` = 不透明（缺失或空 properties）。"""

    def items(self) -> Node | None:
        """数组元素结构；`None` = 未知。"""

    def elements(self) -> Sequence[Node] | None:
        """数组元素节点；真实值给全部，schema 给一个代表。"""

    def length(self) -> int | None:
        """真实数组长度；schema 返回 None（可省略）。"""

    def at(self, index: int) -> Node:
        """真实数组取下标（已由 walk 校验越界）。"""

    def label(self) -> str:
        """诊断用的类型名。"""


class ValueNode:
    """真实值视图。"""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value

    def kinds(self) -> frozenset[str]:
        if isinstance(self.value, Mapping):
            return frozenset({"object"})
        if _is_array_value(self.value):
            return frozenset({"array"})
        return frozenset({"scalar"})

    def dynamic(self) -> bool:
        return True

    def closed(self) -> bool:
        return True

    def properties(self) -> Mapping[str, Node] | None:
        if not isinstance(self.value, Mapping):
            return None
        return {str(key): ValueNode(item) for key, item in self.value.items()}

    def items(self) -> Node | None:
        return None

    def elements(self) -> Sequence[Node] | None:
        if not _is_array_value(self.value):
            return None
        return tuple(ValueNode(item) for item in self.value)

    def length(self) -> int | None:
        return len(self.value) if _is_array_value(self.value) else None

    def at(self, index: int) -> Node:
        return ValueNode(self.value[index])

    def label(self) -> str:
        return type(self.value).__name__


class SchemaNode:
    """声明结构视图（合同模式）。"""

    __slots__ = ("schema",)

    def __init__(self, schema: Mapping[str, Any]) -> None:
        self.schema = schema

    def kinds(self) -> frozenset[str]:
        raw = self.schema.get("type")
        if isinstance(raw, str):
            return frozenset({_normalize_type(raw)})
        if isinstance(raw, list):
            kinds = {_normalize_type(str(item)) for item in raw}
            return frozenset({"unknown"}) if "unknown" in kinds else frozenset(kinds)
        if isinstance(self.schema.get("properties"), Mapping):
            return frozenset({"object"})
        if "items" in self.schema:
            return frozenset({"array"})
        return frozenset({"unknown"})

    def dynamic(self) -> bool:
        return False

    def closed(self) -> bool:
        """对象是否封闭（合同模式 X1）。

        当前恒 True：非空 `properties` 即该层全集，"缺失键"（对象属性、数组元素
        名字两处）算确定失败。将来若某个模型/工具明显需要放宽，**只改这里**为
        False（两处缺失键都变成不透明放行）；语法、遍历、绑定都不动，不要在
        `_step_object` / `_array_by_name` 里加按模型的特例，否则又会回到补丁式演进。
        """
        return True

    def properties(self) -> Mapping[str, Node] | None:
        properties = self.schema.get("properties")
        if not isinstance(properties, Mapping) or not properties:
            return None
        return {str(key): SchemaNode(item if isinstance(item, Mapping) else {}) for key, item in properties.items()}

    def items(self) -> Node | None:
        items = self.schema.get("items")
        return SchemaNode(items) if isinstance(items, Mapping) else None

    def elements(self) -> Sequence[Node] | None:
        items = self.items()
        return (items,) if items is not None else None

    def length(self) -> int | None:
        return None

    def at(self, index: int) -> Node:  # pragma: no cover - schema 不检查越界
        raise AssertionError("schema nodes have no concrete elements")

    def label(self) -> str:
        kinds = self.kinds()
        return "/".join(sorted(kinds)) or "unknown"


def _is_array_value(value: Any) -> bool:
    # str / bytes 是序列但不是数组；契约里「数组」只指 list/tuple。
    return isinstance(value, (list, tuple)) and not isinstance(value, (str, bytes))


def _normalize_type(raw: str) -> str:
    if raw in _STRUCTURAL:
        return raw
    if raw in _SCALARS:
        return "scalar"
    return "unknown"


# --------------------------------------------------------------------------- #
# 遍历（唯一算法）
# --------------------------------------------------------------------------- #
def walk(node: Node, segments: Sequence[str], *, policy: Policy, path: str = "") -> Node | None:
    """沿路径走；返回叶子节点。

    `None` = 「结构不确定，放行」。`ValueNode` + `STRICT` 不会返回 None；
    `SchemaNode` 只建议配 `MONOTONE`（未知类型/多结构种类时会返回 None）。
    确定失败抛 `ReferencePathError`。
    """
    current = node
    walked = path
    for segment in segments:
        walked = f"{walked}.{segment}" if walked else segment
        next_node = _step(current, segment, policy=policy, path=walked)
        if next_node is None:
            return None
        current = next_node
    return current


def _step(node: Node, segment: str, *, policy: Policy, path: str) -> Node | None:
    kinds = node.kinds()
    if "unknown" in kinds:
        return None
    structural = kinds & _STRUCTURAL
    if len(structural) > 1:
        return None  # 多个结构种类：无法确定，交给运行期
    if not structural:
        raise ReferencePathError("not_traversable", path, segment=segment, kind="scalar")
    if next(iter(structural)) == "array":
        return _step_array(node, segment, policy=policy, path=path)
    return _step_object(node, segment, policy=policy, path=path)


def _step_array(node: Node, segment: str, *, policy: Policy, path: str) -> Node | None:
    if _is_index(segment):
        return _array_at(node, segment, path)
    return _array_by_name(node, segment, policy=policy, path=path)


def _array_at(node: Node, segment: str, path: str) -> Node | None:
    """下标：真实值检查越界；schema 只知道元素结构。"""
    length = node.length()
    if length is None:
        return node.items()
    index = int(segment)
    if not -length <= index < length:
        raise ReferencePathError("index_out_of_range", path, index=index, length=length)
    return node.at(index)


def _array_by_name(node: Node, segment: str, *, policy: Policy, path: str) -> Node | None:
    """数组上写名字：真实值扫全部元素，schema 只看一个代表。"""
    elements = node.elements()
    if elements is None:
        return None
    scan = _scan_array_elements(elements, segment, dynamic=node.dynamic())
    if scan is None:
        return None  # 元素结构未知：放行
    hits, hit_keys, available, allow_missing = scan
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        if policy is Policy.STRICT:
            raise ReferencePathError("ambiguous_key", path, segment=segment, candidates=tuple(hit_keys))
        return None
    if allow_missing:
        return None  # 合同模式关闭：数组元素的"缺失键"不拒
    raise ReferencePathError("missing_key", path, segment=segment, available=available)


def _scan_array_elements(
    elements: Sequence[Node], segment: str, *, dynamic: bool
) -> tuple[list[Node], list[str], tuple[str, ...], bool] | None:
    """扫元素里的同名键；`None` = 元素结构未知，调用方放行。"""
    hits: list[Node] = []
    hit_keys: list[str] = []
    available: tuple[str, ...] = ()
    allow_missing = False
    for element in elements:
        element_kinds = element.kinds()
        if "unknown" in element_kinds:
            return None
        if "object" not in element_kinds:
            continue
        properties = element.properties()
        if properties is None:
            if not dynamic:
                return None
            continue
        available = tuple(properties)
        if not element.closed():
            allow_missing = True
        found = _match_keys(properties, segment)
        if found:
            hit_keys.extend(found)
            hits.extend(properties[key] for key in found)
    return hits, hit_keys, available, allow_missing


def _step_object(node: Node, segment: str, *, policy: Policy, path: str) -> Node | None:
    properties = node.properties()
    if properties is None:
        return None  # 不透明对象：放行
    found = _match_keys(properties, segment)
    if len(found) == 1:
        return properties[found[0]]
    if len(found) > 1:
        if policy is Policy.STRICT:
            raise ReferencePathError("ambiguous_key", path, segment=segment, candidates=tuple(found))
        return None  # 歧义：交给运行期的真实值裁决

    if _is_index(segment):
        # 模型常把 `data.item[0]` 写成 `data.0`：唯一数组容器自动下钻。
        arrays = [key for key, child in properties.items() if "array" in child.kinds()]
        if len(arrays) == 1:
            return _step_array(properties[arrays[0]], segment, policy=policy, path=path)
        if len(arrays) > 1:
            if policy is Policy.STRICT:
                raise ReferencePathError("ambiguous_key", path, segment=segment, candidates=tuple(arrays))
            return None

    if node.closed():
        raise ReferencePathError("missing_key", path, segment=segment, available=tuple(properties))
    return None


def _match_keys(properties: Mapping[str, Node], segment: str) -> list[str]:
    """exact → 大小写唯一 → 单复数唯一；返回所有可能的键（可能多于一个）。"""
    if segment in properties:
        return [segment]
    lowered = [key for key in properties if key.lower() == segment.lower()]
    if lowered:
        return lowered
    target = _singular(segment)
    return [key for key in properties if _singular(key) == target]


def _singular(word: str) -> str:
    lowered = word.lower()
    return lowered[:-1] if lowered.endswith("s") and len(lowered) > 1 else lowered


def _is_index(segment: str) -> bool:
    return bool(_INDEX.fullmatch(segment))


# --------------------------------------------------------------------------- #
# 诊断渲染（结构化诊断只有一份，文案按使用侧口径）
# --------------------------------------------------------------------------- #
def render_binding(problem: ReferencePathError) -> str:
    """阶段二口径：保留 `available` / `越界` 这些既有检索词。"""
    if problem.code == "empty_reference":
        return f"空引用: {problem.path!r}"
    if problem.code == "invalid_syntax":
        return f"引用语法非法（引号或方括号未闭合）: {problem.path!r}"
    if problem.code == "missing_key":
        available = ", ".join(problem.available) or "(空对象)"
        return f"{problem.path} not found; available: {available}"
    if problem.code == "ambiguous_key":
        return f"{problem.path}: 歧义，候选 {list(problem.candidates)}"
    if problem.code == "index_out_of_range":
        length = problem.length or 0
        return f"{problem.path}: 下标 {problem.index} 越界（长度 {length}，可用 -{length}..{length - 1}）"
    if problem.code == "not_traversable":
        return f"{problem.path}: 不能继续（上一级不是对象）"
    return f"{problem.path}: {problem.code}"


def render_check(problem: ReferencePathError) -> str:
    """阶段一口径：以「的 …」开头，拼在 `step.arg: 引用 {{…}}` 之后。"""
    if problem.code == "empty_reference":
        return f"是空引用 {problem.path!r}"
    if problem.code == "invalid_syntax":
        return "的语法非法（引号或方括号未闭合）"
    if problem.code == "missing_key":
        available = ", ".join(problem.available) or "(空)"
        return f"的 {problem.path} 不存在；可用字段：{available}"
    if problem.code == "ambiguous_key":
        return f"的 {problem.path} 有歧义（候选：{', '.join(problem.candidates)}）"
    if problem.code == "index_out_of_range":
        return f"的 {problem.path} 下标越界（长度 {problem.length}）"
    if problem.code == "not_traversable":
        return f"的 {problem.path} 无法继续（上一级不是对象）"
    return f"的 {problem.path} 无法解析（{problem.code}）"
