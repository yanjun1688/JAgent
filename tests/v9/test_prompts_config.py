"""系统默认提示词集中配置（prompts.toml + Config.hash）测试。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jagent.pes import job_runner, planning, summarize
from jagent.pes.config import CONFIG_ROOT, ConfigError, load_config
from jagent.pes.job_memory import rollup


def test_default_prompts_loaded_from_toml_and_shared_across_modules() -> None:
    cfg = load_config()
    assert cfg.prompts.planning_system == planning._SYSTEM
    assert cfg.prompts.planning_multi_epoch_suffix == planning._MULTI_EPOCH_SYSTEM_SUFFIX
    assert cfg.prompts.selector_system == planning._SELECTOR_SYSTEM
    assert cfg.prompts.decider_system == job_runner._DECIDER_SYSTEM
    assert cfg.prompts.summarize_system == summarize._SYSTEM
    assert cfg.prompts.summarize_epoch_delta_system == summarize._EPOCH_DELTA_SYSTEM
    assert cfg.prompts.rollup_system == rollup.ROLLUP_LLM_SYSTEM


def test_prompts_toml_changes_config_hash_and_fail_closed(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    shutil.copytree(CONFIG_ROOT, cfg_dir)
    base = load_config(cfg_dir)

    prompts_path = cfg_dir / "prompts.toml"
    text = prompts_path.read_text(encoding="utf-8")
    prompts_path.write_text(text + "\n# trailing comment\n", encoding="utf-8")
    updated = load_config(cfg_dir)
    assert updated.hash != base.hash

    prompts_path.write_text('[planning]\nsystem = ""\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="prompts.toml"):
        load_config(cfg_dir)
