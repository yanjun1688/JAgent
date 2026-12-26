"""Fuyao MCP 连通性自检（原始 MCP + 适配器/registry 两条路径）。

    python scripts/mcp_check.py

读仓库根 `.env` 与包内 `config/mcp.toml`（D-082：服务清单是配置数据，不是代码），
不写事件、不产生 run；只证明「端点可达 + 工具可列 + 工具可调 + 适配器可装配」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jagent.pes.adapters.mcp import MCPClient, discover_mcp_tools, mcp_servers_from_config  # noqa: E402
from jagent.pes.config import load_mcp_servers  # noqa: E402
from jagent.pes.harness.registry import build_tool_registry  # noqa: E402
from jagent.pes.wiring import load_dotenv as _load_dotenv  # noqa: E402


def main() -> int:
    env = _load_dotenv()
    servers = mcp_servers_from_config(load_mcp_servers(), env)
    if not servers:
        print("MCP 未启用：config/mcp.toml 清单为空，或未设置 JAGENT_MCP_API_KEY")
        return 2

    print(f"servers: {[s.name for s in servers]}")
    for server in servers:
        client = MCPClient(server.url, server.api_key)
        client.initialize(timeout=15)
        tools = client.list_tools(timeout=15)
        names = [t["name"] for t in tools]
        print(f"[{server.name}] {len(tools)} tools: {names}")

    builtin = set(build_tool_registry(ROOT).names())
    registry = build_tool_registry(ROOT, external_bundles=discover_mcp_tools(servers))
    registered = [name for name in registry.names() if name not in builtin]
    preview = registered[:6] + (["..."] if len(registered) > 6 else [])
    print(f"registered: {len(registered)} -> {preview}")

    # 自检用的标的：部署环境可覆盖，代码里不写死具体公司/代码。
    ticker = env.get("JAGENT_E2E_TICKER", "600188.SH")
    company = env.get("JAGENT_E2E_COMPANY", "兖矿能源")
    checks = [
        ("meta.get_meta_tickers_search", {"q": company}),
        ("a_share.get_a_share_prices_snapshot", {"thscodes": ticker}),
    ]
    ok_all = True
    for name, args in checks:
        if name not in registered:
            print(f"SKIP {name}（未注册）")
            ok_all = False
            continue
        spec = registry.get(name)
        result = registry.call(name, args, workspace=ROOT, timeout=spec.timeout_s)
        print(f"call {name} -> ok={result.ok} error={result.error_code}")
        print("  " + json.dumps(result.data, ensure_ascii=False)[:400])
        ok_all = ok_all and result.ok

    print("\nRESULT:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
