"""M2 HTTP 双工具：http.read / http.write（W1-M2）。

声明诚实（registry.py:649 纪律）：read=NONE/NATURAL，write=IRREVERSIBLE/NONE
——一个 ToolSpec 只能声明一个 side_effect（contracts.py:557 静态形状），
方法白名单在各自 args 校验层拒绝越界。

测试边界：全部走 httpx.MockTransport（装配期 FakeTransport 注入点），
离线全绿不碰真网；真实网络行为由 e2e_live 公网靶场覆盖（opt-in）。
"""

from __future__ import annotations

import json

import httpx
import re

from jagent.contracts import Budget, Idempotency, PiiPattern, RedactRules, SideEffect
from jagent.environments import ResolvedEnvironment
from jagent.adapters.http_tools import _is_loopback_url, http_tool_bundles
from jagent.harness.registry import ToolRegistry

RESOLVED = ResolvedEnvironment(
    env_id="test_env",
    base_url="https://api.example.com",
    headers={"Authorization": "Bearer sk-secret-token", "X-Channel": "qa"},
    tls_allow_self_signed=False,
)

SECRET = "sk-secret-token"
REDACTED = "<redacted>"

#: 单元测试自备的 PII 白名单（形状与出厂 config/redact.toml 的手机号/邮箱一致）。
_TEST_RULES = RedactRules(
    pii_patterns=(
        PiiPattern(name="cn_mobile", regex=re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")),
        PiiPattern(name="email", regex=re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ),
    pii_fields=frozenset({"phone", "mobile", "email", "id_card"}),
)


def _echo_transport(server: list[httpx.Request], *, status: int = 200) -> httpx.MockTransport:
    """最小回显服务：记录收到的请求，把请求事实 + PII 样本回成 JSON。

    响应故意带 Set-Cookie 与敏感字段——工具必须在边界把它们脱掉，
    测试断言"真相源里只见脱敏形态"。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        server.append(request)
        return httpx.Response(
            status,
            headers={"Set-Cookie": "session=server-cookie-xyz", "Server": "nginx"},
            json={
                "echo_path": request.url.path,
                "echo_method": request.method,
                "auth_seen": request.headers.get("authorization", ""),
                "body_seen": request.content.decode("utf-8", "replace"),
                "phone": "13812345678",
                "email": "qa.team@example.com",
                "order": "ORD-1001",
            },
        )

    return httpx.MockTransport(handler)


def _registry(
    resolved: ResolvedEnvironment | None = RESOLVED,
    *,
    transport: httpx.BaseTransport | None = None,
    budget: Budget | None = None,
) -> ToolRegistry:
    return ToolRegistry(http_tool_bundles(resolved, budget or Budget(), _TEST_RULES, transport=transport))


def _call(registry: ToolRegistry, tool: str, **args: object):
    # http 工具不碰工作区，registry.call 的 workspace 形状必填——传占位路径。
    return registry.call(tool, args, workspace=".")


# --------------------------------------------------------------------------- #
# 声明诚实：双工具的静态合同
# --------------------------------------------------------------------------- #


def test_specs_declare_honest_side_effects() -> None:
    """Given 两个内建工具，When 读它们的合同声明，
    Then read=NONE/NATURAL/readonly（免批），write=IRREVERSIBLE/NONE（gated 由
    planner 按声明强制）；后置条件认 status。"""
    registry = _registry()
    read = registry.get("http.read")
    write = registry.get("http.write")
    assert (read.side_effect, read.idempotency, read.readonly) == (SideEffect.NONE, Idempotency.NATURAL, True)
    assert (write.side_effect, write.idempotency, write.readonly) == (
        SideEffect.IRREVERSIBLE,
        Idempotency.NONE,
        False,
    )
    assert read.postconditions[0].id == "observation_present"
    assert write.postconditions[0].id == "observation_present"


def test_status_is_process_fact_and_trusted() -> None:
    """Given status 是受信进程事实（D-062/D-069），When 读 provenance，
    Then status=PROCESS（可作合同证据），body=DATA。"""
    provenance = _registry().get("http.read").observation_provenance
    assert provenance["status"].value == "process"
    assert provenance["body"].value == "data"


# --------------------------------------------------------------------------- #
# 请求构造与凭据注入
# --------------------------------------------------------------------------- #


def test_read_sends_relative_path_with_injected_auth() -> None:
    """Given http.read GET /orders，When 调用，
    Then 请求打到 base_url + path，注入凭据与业务模板头都在场；观测带 status。"""
    sent: list[httpx.Request] = []
    result = _call(_registry(transport=_echo_transport(sent)), "http.read", method="GET", path="/orders")
    assert result.ok
    assert result.data["status"] == 200
    request = sent[0]
    assert str(request.url) == "https://api.example.com/orders"
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert request.headers["x-channel"] == "qa"


def test_model_headers_cannot_override_injected_credentials() -> None:
    """Given 模型在 args.headers 里塞了 Authorization，When 调用，
    Then 注入凭据强制覆盖（模型永不提供凭据）；普通业务头照传；
    观测里的请求头记录已被脱敏。"""
    sent: list[httpx.Request] = []
    registry = _registry(transport=_echo_transport(sent))
    result = _call(
        registry,
        "http.read",
        method="GET",
        path="/orders",
        headers={"Authorization": "Bearer 模型给的", "X-Trace": "t1"},
    )
    assert sent[0].headers["authorization"] == f"Bearer {SECRET}"
    assert sent[0].headers["x-trace"] == "t1"
    assert result.data["request_headers"]["authorization"] == REDACTED
    assert result.data["request_headers"]["x-trace"] == "t1"


def test_query_params_flatten_into_url() -> None:
    """Given query 参数，When 调用，Then 参数进 URL，观测里的 url 可复现请求。"""
    registry = _registry(transport=_echo_transport([]))
    result = _call(registry, "http.read", method="GET", path="/orders", query={"page": 2, "tag": "vip"})
    assert result.data["url"] == "https://api.example.com/orders?page=2&tag=vip"


def test_read_rejects_write_methods_and_url_escape() -> None:
    """Given http.read 收到写方法 / 绝对 URL / 协议相对路径 / 非根路径 / 读带请求体，
    When 调用，Then 逐条 invalid_args（方法白名单 + SSRF 逃逸防线），
    且一个请求都没发出去。"""
    sent: list[httpx.Request] = []
    registry = _registry(transport=_echo_transport(sent))
    bad_calls = (
        {"method": "POST", "path": "/orders"},
        {"method": "GET", "path": "http://evil.example.com/x"},
        {"method": "GET", "path": "//evil.example.com/x"},
        {"method": "GET", "path": "orders"},
        {"method": "GET", "path": "/orders", "body": '{"x":1}'},
    )
    for args in bad_calls:
        result = _call(registry, "http.read", **args)
        assert not result.ok and result.error_code == "invalid_args", args
    assert sent == []


def test_write_allows_only_write_methods_and_sends_body() -> None:
    """Given http.write 收到 GET（invalid_args）与 POST（放行），When 调用，
    Then 白名单生效；请求体以 JSON 到达。方法分类是启发式不是保证（M2 §5 诚实边界）。"""
    sent: list[httpx.Request] = []
    registry = _registry(transport=_echo_transport(sent))
    assert _call(registry, "http.write", method="GET", path="/orders").error_code == "invalid_args"
    result = _call(registry, "http.write", method="POST", path="/orders", body='{"item":"A","qty":1}')
    assert result.ok
    assert sent[-1].headers["content-type"].startswith("application/json")


def test_write_rejects_url_escape_too() -> None:
    """Given http.write 也收到绝对 URL，When 调用，Then 同样 invalid_args——
    逃逸防线不因为工具能写就放宽。"""
    registry = _registry(transport=_echo_transport([]))
    result = _call(registry, "http.write", method="POST", path="https://evil.example.com/x")
    assert not result.ok and result.error_code == "invalid_args"


# --------------------------------------------------------------------------- #
# 观测诚实：脱敏在工具边界、进真相之前
# --------------------------------------------------------------------------- #


def test_response_credentials_and_pii_redacted_in_data() -> None:
    """Given 响应带 Set-Cookie 与含手机号/邮箱的 JSON 体，When 调用，
    Then data 里的响应头整值掩码、PII 模式掩码，业务值（订单号）不动——
    事件与产物只见过脱敏形态（append-only 不可撤回）。"""
    registry = _registry(transport=_echo_transport([]))
    result = _call(registry, "http.read", method="GET", path="/orders")
    body = json.loads(result.data["body"])
    assert body["phone"] == REDACTED
    assert body["email"] == REDACTED
    assert body["order"] == "ORD-1001"
    # httpx 的 header dict 统一小写键；redact_headers 的按名匹配不受大小写影响。
    assert result.data["response_headers"]["set-cookie"] == REDACTED
    assert result.data["response_headers"]["server"] == "nginx"


def test_request_body_record_is_also_redacted() -> None:
    """Given 写请求体里有手机号，When http.write，
    Then 观测里的 request_body 记录也过 PII 脱敏（发送原文、记录脱敏态）。"""
    sent: list[httpx.Request] = []
    registry = _registry(transport=_echo_transport(sent))
    result = _call(registry, "http.write", method="POST", path="/orders", body='{"phone":"13812345678","qty":1}')
    assert result.ok
    assert "13812345678" not in result.data["request_body"]
    assert sent[-1].content == b'{"phone":"13812345678","qty":1}'


def test_body_cap_truncates_response_bombs() -> None:
    """Given budget.http_body_max_chars=50 而响应远大于此，When 调用，
    Then body 截断到上限内且 body_truncated 如实标记——不吞也不爆。"""
    big_transport = httpx.MockTransport(lambda request: httpx.Response(200, text="x" * 100000))
    registry = _registry(transport=big_transport, budget=Budget(http_body_max_chars=50))
    result = _call(registry, "http.read", method="GET", path="/big")
    assert result.ok
    assert len(result.data["body"]) <= 50
    assert result.data["body_truncated"] is True


# --------------------------------------------------------------------------- #
# 行为细则：重定向 / 传输错误 / 未绑定 / 非 2xx
# --------------------------------------------------------------------------- #


def test_redirects_are_observed_not_followed() -> None:
    """Given 301 响应，When 调用，Then 不自动跟随（status=301 + Location 可见），
    只发一个请求——跨域重定向泄凭据这一类问题在构造上不存在。"""
    sent: list[httpx.Request] = []

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(301, headers={"Location": "https://other.example.com/login"})

    registry = _registry(transport=httpx.MockTransport(redirect_handler))
    result = _call(registry, "http.read", method="GET", path="/orders")
    assert result.ok and result.data["status"] == 301
    assert result.data["response_headers"]["location"] == "https://other.example.com/login"
    assert len(sent) == 1


def test_transport_failures_map_to_stable_codes() -> None:
    """Given 连接拒绝 / 读超时，When 调用，Then 映射到稳定错误码
    connection_reset / timeout（adapters/mcp.py 同族语义），消息带第一现场。"""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    def stall(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow")

    refused = _call(_registry(transport=httpx.MockTransport(refuse)), "http.read", method="GET", path="/x")
    assert not refused.ok and refused.error_code == "connection_reset"

    stalled = _call(_registry(transport=httpx.MockTransport(stall)), "http.read", method="GET", path="/x")
    assert not stalled.ok and stalled.error_code == "timeout"


def test_missing_environment_binding_is_env_not_bound() -> None:
    """Given 装配时没有激活环境，When 调用，
    Then env_not_bound + 人话指引（不是 500，也不是假装成功）。"""
    result = _call(_registry(resolved=None), "http.read", method="GET", path="/x")
    assert not result.ok and result.error_code == "env_not_bound"
    assert "激活" in result.error_message


def test_non_2xx_status_is_observation_not_error() -> None:
    """Given 被测系统返回 500，When 调用，Then ok=True、status=500 是观测——
    被测系统返回什么就是什么，判不判由结论层决定（诚实边界）。"""
    registry = _registry(transport=_echo_transport([], status=500))
    result = _call(registry, "http.read", method="GET", path="/orders")
    assert result.ok and result.data["status"] == 500


# --------------------------------------------------------------------------- #
# 代理策略（D-083 同族）：显式配置目标，loopback 直连
# --------------------------------------------------------------------------- #


def test_loopback_detection() -> None:
    """Given 三类 base_url，When 判定，Then loopback（127.x/localhost）直连、
    外部端点走环境代理——与 MCP 传输同一条纪律。"""
    assert _is_loopback_url("http://127.0.0.1:8000") is True
    assert _is_loopback_url("http://localhost:8021") is True
    assert _is_loopback_url("https://api.example.com") is False
