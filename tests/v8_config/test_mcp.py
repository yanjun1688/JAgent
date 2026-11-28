"""mcp.toml（D-082）解析语义：MCP 服务清单是 I6 数据，不是代码。

fail-closed 解析（schema/字段/重名错都拒启动）；空清单合法 = MCP 关闭。
服务名是工具名前缀（``<name>.<raw_tool>``），重名 = 工具名冲突，装配期才炸太晚。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.config import CONFIG_ROOT, ConfigError, load_config
from jagent.config import _load_mcp, load_mcp_servers
from jagent.contracts import McpServerConfig


# --------------------------------------------------------------------------- #
# 出厂配置
# --------------------------------------------------------------------------- #


def test_shipped_mcp_config_loads_named_servers() -> None:
    """出厂 mcp.toml 能加载：服务名与形状钉住，URL 数据不复制进测试。"""
    servers = load_mcp_servers()
    assert [server.name for server in servers] == ["meta", "a_share", "devtools"]
    for server in servers:
        assert server.url.startswith(("http://", "https://")), "端点必须是完整 http(s) URL"


# --------------------------------------------------------------------------- #
# 解析 fail-closed
# --------------------------------------------------------------------------- #


def _write_mcp(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "mcp.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_config_parses(tmp_path: Path) -> None:
    text = 'schema = "mcp.servers.v1"\n\n[[server]]\nname = "meta"\nurl = "https://example.com/mcp"\n'
    assert _load_mcp(_write_mcp(tmp_path, text)) == (McpServerConfig(name="meta", url="https://example.com/mcp"),)


def test_empty_server_list_is_legal_and_means_off(tmp_path: Path) -> None:
    """空清单合法：MCP 关闭是一个正当部署形态，不是缺配置。"""
    assert _load_mcp(_write_mcp(tmp_path, 'schema = "mcp.servers.v1"\n')) == ()


def test_missing_mcp_file_refuses_startup(config_copy: Path) -> None:
    (config_copy / "mcp.toml").unlink()
    with pytest.raises(ConfigError, match="mcp\\.toml"):
        load_config(config_copy)


def test_schema_mismatch_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "wrong"\n[[server]]\nname = "meta"\nurl = "https://example.com"\n'
    with pytest.raises(ConfigError, match="schema"):
        _load_mcp(_write_mcp(tmp_path, text))


def test_malformed_toml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="无法读取"):
        _load_mcp(_write_mcp(tmp_path, "not [valid toml"))


def test_missing_name_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "mcp.servers.v1"\n[[server]]\nurl = "https://example.com"\n'
    with pytest.raises(ConfigError, match="name"):
        _load_mcp(_write_mcp(tmp_path, text))


def test_missing_url_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "mcp.servers.v1"\n[[server]]\nname = "meta"\n'
    with pytest.raises(ConfigError, match="url"):
        _load_mcp(_write_mcp(tmp_path, text))


def test_blank_url_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "mcp.servers.v1"\n[[server]]\nname = "meta"\nurl = "  "\n'
    with pytest.raises(ConfigError, match="url"):
        _load_mcp(_write_mcp(tmp_path, text))


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "mcp.servers.v1"\n[[server]]\nname = "meta"\nurl = "https://example.com"\nextra = 1\n'
    with pytest.raises(ConfigError, match="未知字段"):
        _load_mcp(_write_mcp(tmp_path, text))


def test_duplicate_server_name_is_rejected(tmp_path: Path) -> None:
    """两个服务同名 = 工具名前缀冲突，必须在加载期拒绝而不是装配期炸。"""
    text = (
        'schema = "mcp.servers.v1"\n'
        '[[server]]\nname = "meta"\nurl = "https://example.com/mcp"\n'
        '[[server]]\nname = "meta"\nurl = "https://example.com/mcp2"\n'
    )
    with pytest.raises(ConfigError, match="重复"):
        _load_mcp(_write_mcp(tmp_path, text))


# --------------------------------------------------------------------------- #
# 路径语义
# --------------------------------------------------------------------------- #


def test_loader_is_package_relative_not_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """chdir 到任意目录不改变加载结果：root 按 ``__file__`` 解析，不按 CWD。"""
    monkeypatch.chdir(tmp_path)
    assert load_mcp_servers() == load_mcp_servers(CONFIG_ROOT)
