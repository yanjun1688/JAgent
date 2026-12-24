"""R4：引用路径矩阵——结构层 sound、值/schema 共用同一套 walk。

不变量（结构层）：
    structure_reject(S, P) ⇒ 对任意满足合同 C(S) 的值 V，binder(V, P) 必失败

这里用真实 walk 的两个策略直接验：schema 模式（MONOTONE）拒绝的路径，
对应的一组"合同内"示例值在值模式（STRICT）下必须全部失败。
"""

from __future__ import annotations

import pytest

from jagent.pes.reference_path import (
    Policy,
    ReferencePathError,
    SchemaNode,
    ValueNode,
    find_references,
    parse_reference,
    split_reference,
    walk,
)

MISSING = object()


def _structure_ok(schema: dict, segments: tuple[str, ...]) -> bool:
    try:
        walk(SchemaNode(schema), segments, policy=Policy.MONOTONE)
        return True
    except ReferencePathError:
        return False


def _bind(value: object, segments: tuple[str, ...]) -> object:
    try:
        return walk(ValueNode(value), segments, policy=Policy.STRICT).value  # type: ignore[union-attr]
    except ReferencePathError:
        return MISSING


ARRAY_OF_OBJECTS = {
    "type": "array",
    "items": {"type": "object", "properties": {"thscode": {"type": "string"}}},
}

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "data": {
            "type": "object",
            "properties": {"item": ARRAY_OF_OBJECTS},
        }
    },
}

UNION_ARRAY_SCHEMA = {
    "type": "object",
    "properties": {"data": {"type": ["array", "null"], "items": ARRAY_OF_OBJECTS["items"]}},
}

CLOSED_SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}

EXACT_ZERO_SCHEMA = {
    "type": "object",
    "properties": {
        "0": {"type": "string"},
        "arr": ARRAY_OF_OBJECTS,
    },
}


def test_array_name_is_accepted_by_both_modes() -> None:
    """R4：`data.item.thscode`（数组上写名字）——binder 能解析，checker 不能拒。"""
    segments = ("data", "item", "thscode")
    assert _structure_ok(SEARCH_SCHEMA, segments)
    assert _bind({"data": {"item": [{"thscode": "600519.SH"}]}}, segments) == "600519.SH"


def test_union_array_is_drilled() -> None:
    """R4：`["array","null"]` 要当 array 校验（旧 checker 直接放行）。"""
    assert _structure_ok(UNION_ARRAY_SCHEMA, ("data", "0", "thscode"))
    assert _bind({"data": [{"thscode": "x"}]}, ("data", "0", "thscode")) == "x"
    # 同一 schema 下缺失键是确定失败：结构层拒，值模式也必须失败。
    assert not _structure_ok(UNION_ARRAY_SCHEMA, ("data", "0", "nope"))
    assert _bind({"data": [{"thscode": "x"}]}, ("data", "0", "nope")) is MISSING


def test_missing_key_in_closed_object_is_rejected() -> None:
    assert not _structure_ok(CLOSED_SCHEMA, ("b",))
    assert _bind({"a": "x"}, ("b",)) is MISSING


def test_index_into_object_without_array_is_rejected() -> None:
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    assert not _structure_ok(schema, ("0",))
    assert _bind({"a": "x"}, ("0",)) is MISSING


def test_name_on_scalar_is_rejected() -> None:
    schema = {"type": "string"}
    assert not _structure_ok(schema, ("x",))
    assert _bind("abc", ("x",)) is MISSING


def test_exact_key_wins_over_index_drill() -> None:
    """R4 修正：对象里真有键 `"0"` 时，两种模式都先按键，不先下钻。"""
    assert _structure_ok(EXACT_ZERO_SCHEMA, ("0",))
    assert _bind({"0": "zero", "arr": [{"thscode": "x"}]}, ("0",)) == "zero"


def test_negative_index_is_supported() -> None:
    assert _structure_ok(ARRAY_OF_OBJECTS, ("-1", "thscode"))
    assert _bind([{"thscode": "a"}, {"thscode": "b"}], ("-1", "thscode")) == "b"


def test_case_ambiguity_defers_to_runtime() -> None:
    """D1：schema 里 `Item`/`item` 同时存在，MONOTONE 放行，由真实值裁决。"""
    schema = {"type": "object", "properties": {"Item": {"type": "string"}, "item": {"type": "string"}}}
    assert _structure_ok(schema, ("ITEM",))
    assert _bind({"Item": "one"}, ("ITEM",)) == "one"
    assert _bind({"Item": "one", "item": "two"}, ("ITEM",)) is MISSING


def test_array_name_multiple_hits_defers_in_schema_mode() -> None:
    """schema 只有一份元素结构，不能预判"多个元素都有"——放行，运行期报歧义。"""
    assert _structure_ok(ARRAY_OF_OBJECTS, ("thscode",))
    assert _bind([{"thscode": "a"}, {"thscode": "b"}], ("thscode",)) is MISSING


def test_unknown_items_and_opaque_objects_are_deferred() -> None:
    assert _structure_ok({"type": "array"}, ("0", "x"))
    assert _bind([{"x": 1}], ("0", "x")) == 1
    assert _structure_ok({"type": "object", "properties": {}}, ("a",))
    assert _structure_ok({"type": "object"}, ("a",))


def test_type_missing_but_properties_present_is_object() -> None:
    schema = {"properties": {"a": {"type": "string"}}}
    assert _structure_ok(schema, ("a",))
    assert _bind({"a": "x"}, ("a",)) == "x"


def test_contract_mode_ignores_additional_properties() -> None:
    """X1：合同模式把非空 properties 当全集；`additionalProperties:true` 不改变口径。"""
    schema = {"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": True}
    assert not _structure_ok(schema, ("b",))
    assert _bind({"a": "x"}, ("b",)) is MISSING


def test_bytes_are_not_arrays() -> None:
    assert ValueNode(b"abc").kinds() == frozenset({"scalar"})


@pytest.mark.parametrize(
    ("schema", "segments", "values"),
    [
        (CLOSED_SCHEMA, ("b",), [{"a": "x"}, {}]),
        ({"type": "string"}, ("x",), ["abc"]),
        ({"type": "object", "properties": {"a": {"type": "string"}}}, ("0",), [{"a": "x"}]),
        (UNION_ARRAY_SCHEMA, ("data", "0", "nope"), [{"data": [{"thscode": "x"}]}, {"data": []}]),
    ],
)
def test_structure_rejection_implies_binding_failure(
    schema: dict, segments: tuple[str, ...], values: list[object]
) -> None:
    """单调性的最小可执行形式：结构层拒绝 ⇒ 所有合同内示例值都绑不出来。"""
    assert not _structure_ok(schema, segments), "本用例应当被结构层拒绝"
    for value in values:
        assert _bind(value, segments) is MISSING, (schema, segments, value)


def test_closed_false_relaxes_object_and_array_item_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """`closed=False` 必须同时放宽对象缺失键与数组元素缺失键（否则不是单点）。"""
    assert not _structure_ok(ARRAY_OF_OBJECTS, ("nope",)), "默认 closed=True 时数组元素缺失必须拒"
    monkeypatch.setattr(SchemaNode, "closed", lambda self: False)
    assert _structure_ok(CLOSED_SCHEMA, ("b",))
    assert _structure_ok(ARRAY_OF_OBJECTS, ("nope",))
    # 值模式仍是真实封闭：没有"额外键"可放行。
    assert _bind({"a": "x"}, ("b",)) is MISSING


def test_reference_path_is_pure_stdlib() -> None:
    """模块 doc 承诺纯 stdlib：不 import 任何 pes/jagent 模块（防层级回退）。"""
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "src/jagent/pes/reference_path.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, node.module
            assert node.module and not node.module.startswith(("jagent", "pes")), node.module
        elif isinstance(node, ast.Import):
            assert all(not alias.name.startswith(("jagent", "pes")) for alias in node.names), node.names


def test_reference_language_has_one_parser() -> None:
    """语法只有一份：带括号/不带括号、负下标、点下标都归一到同一组段。"""
    assert split_reference("t1.data.item[-1].thscode") == ["t1", "data", "item", "-1", "thscode"]
    assert split_reference("{{t1.data.0.thscode}}") == ["t1", "data", "0", "thscode"]
    matches = find_references("a={{t1.data.0.x}}; b={{t2.y}}")
    assert [match.reference.step_id for match in matches] == ["t1", "t2"]
    assert [match.text for match in matches] == ["{{t1.data.0.x}}", "{{t2.y}}"]
    assert matches[0].start == 2 and matches[0].end == 2 + len("{{t1.data.0.x}}")


@pytest.mark.parametrize(
    "raw",
    [
        "t4.output_files['outputs/green-sketch-apis.md']",
        't4.output_files["outputs/green-sketch-apis.md"]',
        "t4.output_files.'outputs/green-sketch-apis.md'",
    ],
)
def test_quoted_key_with_dot_is_one_literal_segment(raw: str) -> None:
    ref = parse_reference("{{" + raw + "}}")
    assert ref.step_id == "t4"
    assert ref.segments == ("output_files", "outputs/green-sketch-apis.md")
    assert parse_reference(ref.text) == ref


def test_quoted_segment_escapes_and_surrounding_brackets() -> None:
    ref = parse_reference("""t1.output_files["a'b.c\\\"d.md"]""")
    assert ref.segments == ("output_files", "a'b.c\"d.md")
    assert parse_reference(ref.text) == ref


def test_find_references_keeps_quoted_placeholders_intact() -> None:
    text = "doc={{t4.output_files['outputs/green-sketch-apis.md']}}; ok={{t9.value}}"
    matches = find_references(text)
    assert [(m.reference.step_id, m.reference.segments) for m in matches] == [
        ("t4", ("output_files", "outputs/green-sketch-apis.md")),
        ("t9", ("value",)),
    ]
    assert text[matches[0].start : matches[0].end] == "{{t4.output_files['outputs/green-sketch-apis.md']}}"


@pytest.mark.parametrize(
    "raw",
    [
        "t1.output_files['unterminated]",
        't1.output_files["unterminated]',
        "t1.output_files['ok'",
        "t1.files[0",
    ],
)
def test_malformed_quoted_segment_is_rejected(raw: str) -> None:
    with pytest.raises(ReferencePathError):
        parse_reference(raw)


def test_binding_accepts_braced_reference() -> None:
    from jagent.pes.harness.binding import resolve

    roots = {"t1": {"data": [{"x": 5}]}}
    assert resolve("t1.data.0.x", roots) == 5
    assert resolve("{{t1.data.0.x}}", roots) == 5


def test_executor_keeps_type_for_whole_placeholder_and_substitutes_embedded() -> None:
    """executor 的两种绑定模式共用同一份 span：整串保留类型，嵌串转字符串。"""
    from jagent.pes.harness.executor import _bind_value

    roots = {"t1": {"data": [{"x": 5}]}}
    assert _bind_value("{{t1.data.0.x}}", roots) == 5
    assert _bind_value("n={{t1.data.0.x}}", roots) == "n=5"
    assert _bind_value("  n={{t1.data.0.x}}", roots) == "  n=5"
    assert _bind_value("plain", roots) == "plain"
