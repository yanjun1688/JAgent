"""M3 脱敏（PRD 铁律 10）：凭证 header 整值替换 + PII 保守白名单。

边界事实（用户裁决 D-086 对齐）：事件是 append-only（I1）——PII 一旦进观测
就是真相源，事后无法撤回；所以脱敏必须发生在"进真相"之前（工具边界），
而不是导出时补救。唯一实现在 ``jagent/logsupport.py``（D-064："能修一处不修
两处"），PII 规则是数据（I6），从 ``config/redact.toml`` 装载。

已知边界（如实声明）：自由文本里的 Cookie 值/随机 token 无法靠模式可靠识别，
结构化 header 由 :func:`redact_headers` 整值替换覆盖，自由文本不承诺。
"""

from __future__ import annotations

import re
from typing import Any

from jagent.contracts import PiiPattern, RedactRules
from jagent.logsupport import CREDENTIAL_HEADERS, redact_headers, redact_personal

REDACTED = "<redacted>"


def _rules(extra_fields: tuple[str, ...] = ()) -> RedactRules:
    """单元测试自备的保守白名单（形状与出厂 config/redact.toml 一致）。"""
    return RedactRules(
        pii_patterns=(
            PiiPattern(name="cn_mobile", regex=re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")),
            PiiPattern(name="email", regex=re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
            PiiPattern(
                name="cn_id",
                regex=re.compile(
                    r"(?<![0-9Xx])[1-9][0-9]{5}(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])"
                    r"(?:0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx](?![0-9Xx])"
                ),
            ),
        ),
        pii_fields=frozenset({"phone", "mobile", "email", "id_card", *extra_fields}),
    )


# --------------------------------------------------------------------------- #
# 凭证 header：结构化整值替换
# --------------------------------------------------------------------------- #


def test_redact_headers_masks_credential_headers_case_insensitively() -> None:
    """Given 业务响应带大小写混杂的凭证 header，When 结构化脱敏，
    Then 凭证类整值替换，标记统一；不靠正则猜值。"""
    masked = redact_headers(
        {
            "Authorization": "Bearer sk-real-secret-token",
            "content-type": "application/json",
            "SET-COOKIE": "sessionid=abc123; HttpOnly",
            "X-Request-Id": "req-42",
        }
    )
    assert masked["Authorization"] == REDACTED
    assert masked["SET-COOKIE"] == REDACTED
    assert masked["content-type"] == "application/json"
    assert masked["X-Request-Id"] == "req-42"
    assert frozenset(
        {"authorization", "proxy-authorization", "cookie", "set-cookie", "www-authenticate"}
    ) == CREDENTIAL_HEADERS


def test_redact_headers_never_leaks_value_via_regex_miss() -> None:
    """Given 凭证值长得不像任何已知 token 形态（中文、空格、特殊符号），
    When 整值替换，Then 原值任何片段都不残留——这是与正则兜底的本质差别。"""
    masked = redact_headers({"Cookie": "session=张三的会话值; Path=/"})
    assert masked["Cookie"] == REDACTED


def test_redact_headers_is_total_on_non_string_values() -> None:
    """Given header 值不是字符串（上游库可能给 int/list），When 脱敏，
    Then 不抛异常：非凭证值转 str 原样保留，凭证值照常整值替换。"""
    masked = redact_headers({"Retry-After": 30, "Set-Cookie": ["a=1", "b=2"], "X-Ok": None})
    assert masked["Retry-After"] == "30"
    assert masked["Set-Cookie"] == REDACTED
    assert masked["X-Ok"] == "None"


# --------------------------------------------------------------------------- #
# PII 保守白名单
# --------------------------------------------------------------------------- #


def test_redact_personal_masks_phone_email_id_in_free_text() -> None:
    """Given 自由文本嵌着手机号/邮箱/身份证，When 模式脱敏，
    Then 三类都掩码，且掩码不吞上下文（前后文字保留）。"""
    text = "联系 13812345678 或 qa.team+tag@example.com，证件 11010519900307891X"
    out = redact_personal(text, _rules())
    assert "13812345678" not in out
    assert "qa.team+tag@example.com" not in out
    assert "11010519900307891X" not in out
    assert "联系" in out and "或" in out and "证件" in out
    assert out.count(REDACTED) == 3


def test_redact_personal_spares_ordinary_numbers() -> None:
    """Given 文本里的业务数字（订单号、金额、时间、短号），When 模式脱敏，
    Then 一个都不动——误杀会破坏"结论可复算"（铁律 11）。"""
    text = "订单 ORD-1001 金额 99 元，库存差 -1，2026-11-29 14:32:00，分机 8021，工单 20261129001"
    assert redact_personal(text, _rules()) == text


def test_redact_personal_walks_structures_by_field_name() -> None:
    """Given 结构化响应里 phone/email/id_card 键（任意嵌套），When 脱敏，
    Then 命中字段名规则的整体掩码（不依赖值长得像不像），普通键原样。"""
    record: dict[str, Any] = {
        "order_id": "ORD-1001",
        "phone": "13812345678",
        "contact": {"email": "qa@example.com", "note": "备用号 13987654321"},
        "items": [{"name": "商品 A", "price": 99}],
        "id_card": "不是证件号也整值掩码",
    }
    out = redact_personal(record, _rules())
    assert out["order_id"] == "ORD-1001"
    assert out["phone"] == REDACTED
    assert out["id_card"] == REDACTED
    assert out["contact"]["email"] == REDACTED
    assert out["contact"]["note"] == f"备用号 {REDACTED}"
    assert out["items"] == [{"name": "商品 A", "price": 99}]
    # 输入不被就地修改（append-only 世界里，副作用是事故之源）。
    assert record["phone"] == "13812345678"


def test_redact_personal_keeps_types_and_is_idempotent() -> None:
    """Given 已脱敏的值再过一遍 / 非 str 类型，When 脱敏，
    Then 幂等（掩码不再二次变化），int/None/bool 原样返回。"""
    once = redact_personal("手机 13812345678", _rules())
    assert redact_personal(once, _rules()) == once
    assert redact_personal({"count": 99, "flag": True, "none": None}, _rules()) == {
        "count": 99,
        "flag": True,
        "none": None,
    }


def test_redact_personal_with_empty_rules_is_identity() -> None:
    """Given 空规则（部署显式关闭 PII 识别是合法形态），When 脱敏，
    Then 恒等返回——规则是数据，"关"不是一个隐式行为。"""
    text = "13812345678 and a@b.com"
    assert redact_personal(text, RedactRules()) == text
    assert redact_personal({"phone": "13812345678"}, RedactRules()) == {"phone": "13812345678"}
