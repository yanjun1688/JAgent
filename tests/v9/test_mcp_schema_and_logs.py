"""回归测试：MCP 信封 outputSchema 解包与日志默认不截断。"""

from __future__ import annotations

from jagent.pes import logsupport
from jagent.pes.adapters.mcp import _observations_schema


def test_mcp_observations_schema_unwraps_envelope_and_preserves_defs() -> None:
    enveloped_tool = {
        "name": "get_meta_tickers_search",
        "outputSchema": {
            "type": "object",
            "$defs": {
                "Payload": {
                    "type": "object",
                    "properties": {"item": {"type": "array"}},
                }
            },
            "properties": {
                "code": {"type": "integer"},
                "request_id": {"type": "string"},
                "message": {"type": "string"},
                "data": {"$ref": "#/$defs/Payload"},
            },
        },
    }
    schema = _observations_schema(enveloped_tool)
    assert schema is not None
    inner = schema["properties"]["data"]
    assert inner["$ref"] == "#/$defs/Payload"
    assert "$defs" in inner and "Payload" in inner["$defs"]

    plain_tool = {
        "name": "plain_query",
        "outputSchema": {
            "type": "object",
            "properties": {"items": {"type": "array"}, "total": {"type": "integer"}},
        },
    }
    plain_schema = _observations_schema(plain_tool)
    assert plain_schema is not None
    assert plain_schema["properties"]["data"] == plain_tool["outputSchema"]


def test_logsupport_no_default_truncation() -> None:
    long_short = logsupport.short("a" * 5000)
    assert len(long_short) == 5000
    assert "…" not in long_short

    long_block = logsupport.blocks(("data", "b" * 10000))
    assert "b" * 10000 in long_block
    assert "截断" not in long_block

    explicit_short = logsupport.short("a" * 50, limit=10)
    assert explicit_short == ("a" * 10) + "…(50 chars)"
    explicit_block = logsupport.blocks(("data", "b" * 50), limit=10)
    assert "截断 40 字符" in explicit_block
