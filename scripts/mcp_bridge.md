# Chrome DevTools MCP 桥（本地部署说明）

`chrome-devtools-mcp` 官方只有 stdio 传输（上游 issue #543），JAgent 的 MCP
适配器只讲 JSON-RPC over HTTP POST（`jagent/adapters/mcp.py`）。用 supergateway
把 stdio 转成 Streamable HTTP 即可接入 `config/mcp.toml`，不改一行代码：

```bash
npx -y supergateway --stdio "npx -y chrome-devtools-mcp@latest" \
  --outputTransport streamableHttp --stateful --sessionTimeout 3600000 \
  --port 8030 --host 127.0.0.1
```

- 端点：`http://127.0.0.1:8030/mcp`
- **必须 `--stateful`**：默认 stateless 模式每个请求起一个新 stdio 子进程、用完即弃，
  chrome-devtools 的浏览器状态（开过的页面）活不过一次工具调用——`new_page` 自带
  启动浏览器能过，`take_snapshot` 这类依赖已有页面的调用会报 `No page found`。
  stateful 模式子进程常驻，浏览器跨 run 存活。
- 桥没启动时 JAgent 发现阶段警告跳过该服务，其余服务不受影响
- 首次 `tools/call` 会拉起本机 Chrome（stable channel）；默认有头模式
- 已知边界：Google 对代理出口 IP + 自动化浏览器返回 429/`/sorry/` 人机验证页
  （2026-11-28 实测）；Bing 无此拦截
- 重启顺序：先起桥、再起 JAgent（JAgent 的 initialize 必须是子进程的第一个
  MCP 客户端，重复 initialize 会让 chrome-devtools-mcp 退出）
