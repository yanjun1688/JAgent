"""共享夹具：把包内 ``config/`` 复制到 tmp，供需要改配置的用例使用。

``load_config(root)`` 的 root 是包内的 config 目录；D-061 后配置指纹只覆盖
``config/**``，不再有兄弟目录 ``gate/policy.md``。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jagent.config import CONFIG_ROOT


@pytest.fixture()
def config_copy(tmp_path: Path) -> Path:
    root = tmp_path / "config"
    shutil.copytree(CONFIG_ROOT, root)
    return root
