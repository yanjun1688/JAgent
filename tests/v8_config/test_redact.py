"""redact.toml（M3 / PRD 铁律 10）解析语义：PII 白名单是 I6 数据，不是代码。

fail-closed 解析（schema/字段/正则错都拒启动）；空 ``[pii]`` 清单合法 =
"PII 识别显式关闭"。模式名重复拒绝（审计溯源要求一一对应）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.config import ConfigError, load_config
from jagent.config import _load_redact
from jagent.contracts import PiiPattern, RedactRules


# --------------------------------------------------------------------------- #
# 出厂配置
# --------------------------------------------------------------------------- #


def test_shipped_redact_config_loads_conservative_whitelist() -> None:
    """出厂 redact.toml 能加载：保守白名单（手机号/邮箱/身份证 + 常见字段名）
    是用户裁决的 W1 范围；模式名钉住，正则本体是数据不复制进测试。"""
    rules = load_config().redact
    assert [pattern.name for pattern in rules.pii_patterns] == ["cn_mobile", "email", "cn_id"]
    assert {"phone", "mobile", "email", "id_card"} <= rules.pii_fields


def test_shipped_rules_mask_contact_info_and_spare_order_numbers() -> None:
    """出厂规则端到端语义：联系方式掩码、订单号不动（与单元测试同一条铁律，
    这里钉的是"出厂配置本身"）。"""
    from jagent.logsupport import redact_personal

    rules = load_config().redact
    text = "联系 13812345678；订单 ORD-1001"
    out = redact_personal(text, rules)
    assert "13812345678" not in out
    assert "ORD-1001" in out


# --------------------------------------------------------------------------- #
# 解析 fail-closed
# --------------------------------------------------------------------------- #


def _write_redact(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "redact.toml"
    path.write_text(text, encoding="utf-8")
    return path


_VALID = (
    'schema = "redact.rules.v1"\n'
    "\n"
    "[pii]\n"
    'fields = ["phone", "email"]\n'
    "\n"
    "[[pii.pattern]]\n"
    'name = "cn_mobile"\n'
    'regex = "(?<![0-9])1[3-9][0-9]{9}(?![0-9])"\n'
)


def test_valid_config_parses(tmp_path: Path) -> None:
    rules = _load_redact(_write_redact(tmp_path, _VALID))
    assert rules == RedactRules(
        pii_patterns=(PiiPattern(name="cn_mobile", regex=rules.pii_patterns[0].regex),),
        pii_fields=frozenset({"phone", "email"}),
    )


def test_empty_pii_section_is_legal_and_means_off(tmp_path: Path) -> None:
    """空规则合法：PII 识别显式关闭是正当部署形态，不是缺配置。"""
    assert _load_redact(_write_redact(tmp_path, 'schema = "redact.rules.v1"\n')) == RedactRules()


def test_missing_redact_file_refuses_startup(config_copy: Path) -> None:
    (config_copy / "redact.toml").unlink()
    with pytest.raises(ConfigError, match="redact\\.toml"):
        load_config(config_copy)


def test_schema_mismatch_is_rejected(tmp_path: Path) -> None:
    text = _VALID.replace('schema = "redact.rules.v1"', 'schema = "wrong"', 1)
    with pytest.raises(ConfigError, match="schema"):
        _load_redact(_write_redact(tmp_path, text))


def test_malformed_toml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="无法读取"):
        _load_redact(_write_redact(tmp_path, "schema = \nbroken"))


def test_pattern_missing_name_is_rejected(tmp_path: Path) -> None:
    text = _VALID.replace('name = "cn_mobile"\n', "", 1)
    with pytest.raises(ConfigError, match="name"):
        _load_redact(_write_redact(tmp_path, text))


def test_pattern_missing_regex_is_rejected(tmp_path: Path) -> None:
    text = _VALID.replace('regex = "(?<![0-9])1[3-9][0-9]{9}(?![0-9])"\n', "", 1)
    with pytest.raises(ConfigError, match="regex"):
        _load_redact(_write_redact(tmp_path, text))


def test_uncompilable_regex_is_rejected(tmp_path: Path) -> None:
    text = _VALID.replace(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])", r"(?<=未闭合[", 1)
    with pytest.raises(ConfigError, match="正则"):
        _load_redact(_write_redact(tmp_path, text))


def test_duplicate_pattern_name_is_rejected(tmp_path: Path) -> None:
    extra = '\n[[pii.pattern]]\nname = "cn_mobile"\nregex = "x"\n'
    with pytest.raises(ConfigError, match="重复"):
        _load_redact(_write_redact(tmp_path, _VALID + extra))


def test_unknown_pattern_field_is_rejected(tmp_path: Path) -> None:
    extra = 'description = "为什么不该有"\n'
    text = _VALID.replace('name = "cn_mobile"\n', 'name = "cn_mobile"\n' + extra, 1)
    with pytest.raises(ConfigError, match="未知字段"):
        _load_redact(_write_redact(tmp_path, text))


def test_non_string_field_name_is_rejected(tmp_path: Path) -> None:
    text = _VALID.replace('fields = ["phone", "email"]', "fields = [1, 2]", 1)
    with pytest.raises(ConfigError, match="字段名"):
        _load_redact(_write_redact(tmp_path, text))


def test_rules_flow_into_config_hash(config_copy: Path) -> None:
    """规则进 config hash（I6）：改一条正则 = 换部署指纹，run.started 可归因。"""
    before = load_config(config_copy).hash
    path = config_copy / "redact.toml"
    path.write_text(_VALID + '\n[[pii.pattern]]\nname = "bank_card"\nregex = "[0-9]{16,19}"\n', encoding="utf-8")
    after = load_config(config_copy).hash
    assert after != before
