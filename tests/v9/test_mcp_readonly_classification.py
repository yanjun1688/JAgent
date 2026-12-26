"""TDD：MCP 工具只读/不可逆分级（高德查询工具、MCP annotations、中文描述与 deny-first 兜底）。"""

from __future__ import annotations

from jagent.pes.adapters.mcp import _tool_capability
from jagent.pes.contracts import SideEffect


def test_amap_readonly_tools_do_not_require_approval() -> None:
    amap_tools = [
        {"name": "maps_geo", "description": "将详细的结构化地址转换为经纬度坐标"},
        {"name": "maps_weather", "description": "根据城市名称或者标准adcode查询指定城市的天气"},
        {"name": "maps_direction_transit_integrated", "description": "公共交通路径规划"},
        {"name": "maps_distance", "description": "测量两个经纬度坐标之间的距离"},
        {"name": "maps_around_search", "description": "周边搜，搜索出radius半径范围的POI"},
    ]
    for tool in amap_tools:
        side, _idem, readonly = _tool_capability(tool)
        assert side is SideEffect.NONE, tool["name"]
        assert readonly is True, tool["name"]


def test_mcp_annotations_readonly_and_destructive_hints() -> None:
    side_ro, _idem, ro = _tool_capability(
        {"name": "custom_op", "description": "opaque", "annotations": {"readOnlyHint": True}}
    )
    assert side_ro is SideEffect.NONE
    assert ro is True

    side_dest, _idem, ro_dest = _tool_capability(
        {
            "name": "custom_search",
            "description": "search and wipe",
            "annotations": {"readOnlyHint": True, "destructiveHint": True},
        }
    )
    assert side_dest is SideEffect.IRREVERSIBLE
    assert ro_dest is False


def test_chinese_write_and_unknown_tools_stay_irreversible() -> None:
    for tool in [
        {"name": "ticket_helper", "description": "查询并提交订单"},
        {"name": "file_sync", "description": "删除远程目录"},
        {"name": "opaque_tool", "description": "does something unspecified"},
    ]:
        side, _idem, readonly = _tool_capability(tool)
        assert side is SideEffect.IRREVERSIBLE, tool["name"]
        assert readonly is False, tool["name"]
