"""protect.toml（D-054）解析与匹配语义。

高危清单是 I6 旋钮：fail-closed 解析（schema/字段/空清单错都拒启动），
匹配语义 = 等值或前缀（目录=子树全保）+ win32 大小写折叠。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from jagent.config import ConfigError, ProtectRule, load_config
from jagent.config import _load_protect
from jagent.harness.registry import _protected_reason

RULES = (ProtectRule(pattern=".git", reason="版本库"),)


# --------------------------------------------------------------------------- #
# 出厂配置
# --------------------------------------------------------------------------- #


def test_shipped_protect_config_matches_defaults() -> None:
    """出厂 protect.toml 与 contracts.DEFAULT_PROTECT_RULES 同源——两处必须一致。"""
    from jagent.contracts import DEFAULT_PROTECT_RULES

    config = load_config()
    assert [rule.pattern for rule in config.protect] == [rule.pattern for rule in DEFAULT_PROTECT_RULES]
    assert [rule.pattern for rule in config.protect] == [".git", ".env", ".sandbox/home"]


# --------------------------------------------------------------------------- #
# 解析 fail-closed
# --------------------------------------------------------------------------- #


def _write_protect(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "protect.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_config_parses(tmp_path: Path) -> None:
    rules = _load_protect(
        _write_protect(tmp_path, 'schema = "fs.protect.v1"\n\n[[target]]\npattern = ".git"\nreason = "r"\n')
    )
    assert rules == (ProtectRule(pattern=".git", reason="r"),)


def test_schema_mismatch_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="schema"):
        _load_protect(_write_protect(tmp_path, 'schema = "wrong"\n[[target]]\npattern = ".git"\nreason = "r"\n'))


def test_malformed_toml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="无法读取"):
        _load_protect(_write_protect(tmp_path, "not [valid toml"))


def test_missing_pattern_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="pattern"):
        _load_protect(_write_protect(tmp_path, 'schema = "fs.protect.v1"\n[[target]]\nreason = "r"\n'))


def test_missing_reason_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="reason"):
        _load_protect(_write_protect(tmp_path, 'schema = "fs.protect.v1"\n[[target]]\npattern = ".git"\n'))


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    text = 'schema = "fs.protect.v1"\n[[target]]\npattern = ".git"\nreason = "r"\nextra = 1\n'
    with pytest.raises(ConfigError, match="未知字段"):
        _load_protect(_write_protect(tmp_path, text))


def test_empty_rule_list_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="至少一条"):
        _load_protect(_write_protect(tmp_path, 'schema = "fs.protect.v1"\n'))


def test_reason_is_optional_never(tmp_path: Path) -> None:
    """reason 为空串同样拒——保护规则必须说清为什么。"""
    text = 'schema = "fs.protect.v1"\n[[target]]\npattern = ".git"\nreason = ""\n'
    with pytest.raises(ConfigError, match="reason"):
        _load_protect(_write_protect(tmp_path, text))


# --------------------------------------------------------------------------- #
# 匹配语义
# --------------------------------------------------------------------------- #


def test_prefix_semantics_protects_subtree() -> None:
    rules = (ProtectRule(pattern=".git", reason="r"),)
    assert _protected_reason(".git", rules) is not None
    assert _protected_reason(".git/HEAD", rules) is not None
    assert _protected_reason(".git/objects/ab/cd", rules) is not None


def test_similar_names_are_not_protected() -> None:
    rules = (ProtectRule(pattern=".git", reason="r"),)
    assert _protected_reason(".gitignore", rules) is None, "前缀匹配不得吞掉 .gitignore"
    assert _protected_reason("legacy/.git_backup", rules) is None


def test_casefold_applies_on_windows_only() -> None:
    rules = (ProtectRule(pattern=".git", reason="r"),)
    reason = _protected_reason(".GIT/HEAD", rules)
    if sys.platform == "win32":
        assert reason is not None, "NTFS 大小写不敏感：.GIT 必须等价于 .git"
    else:
        assert reason is None, "POSIX 大小写敏感：.GIT 是另一个目录"


def test_pattern_slashes_are_normalized() -> None:
    rules = (ProtectRule(pattern=".sandbox/home/", reason="r"),)
    assert _protected_reason(".sandbox/home", rules) is not None
    assert _protected_reason(".sandbox/home/dev", rules) is not None
