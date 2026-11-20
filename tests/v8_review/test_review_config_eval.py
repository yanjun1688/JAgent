r"""评审发现 · 配置 / 评估 / 脚本缺陷复现。

对应审查报告的 Major：eval 缺失不拒绝启动、inline prompt 不进 config_hash、
evaluation 读错 payload 层级；以及 Minor：mcp_check 的 tuple/dict 混淆、
demo 传了 build_app 不存在的关键字参数。
"""

from __future__ import annotations

import ast
import inspect
import shutil
from pathlib import Path

import pytest

from jagent.agent import llm_planner
from jagent.api.__main__ import _load_dotenv
from jagent.app import demo
from jagent.config import CONFIG_ROOT, ConfigError, load_config
from jagent.contracts import EventType
from jagent.evaluation import CheckDef, _Attempt, _check_advice_delivered
from jagent.wiring import build_app

from .conftest import raw_event


# --------------------------------------------------------------------------- #
# RVW-18 eval/tasks.toml 缺失竟然还能启动
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-18",
    reason="load_config 的必检清单不含 config/eval/tasks.toml，rglob 只是把它从 hash 里静默省略，启动照常成功",
)
def test_missing_eval_corpus_refuses_startup(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    config_dir = package / "config"
    shutil.copytree(CONFIG_ROOT, config_dir)
    (package / "gate").mkdir()
    shutil.copy(CONFIG_ROOT.parent / "gate" / "policy.md", package / "gate" / "policy.md")

    (config_dir / "eval" / "tasks.toml").unlink()

    with pytest.raises(ConfigError, match="tasks.toml"):
        load_config(config_dir)


# --------------------------------------------------------------------------- #
# RVW-19 inline 合规约束不进 config_hash
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-19",
    reason="planner 的 ## 硬约束 / 输出格式是 Python 字面量，config_hash 只覆盖 config/**，改合规行为不改变 run 指纹",
)
def test_planner_compliance_rules_are_externalized_into_hashed_config() -> None:
    source = Path(llm_planner.__file__).read_text(encoding="utf-8")

    assert "## 硬约束" not in source, (
        "合规约束内联在代码里，不在 config_hash 覆盖范围（违反 I6）"
    )


# --------------------------------------------------------------------------- #
# RVW-20 evaluation 从错误层级读 fallback / partial
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-20",
    reason="_check_advice_delivered 从 advice.delivered 顶层读 fallback，report 模式的真值在 delivery.fallback 里",
)
def test_report_mode_delivery_fallback_is_read_from_the_payload() -> None:
    event = raw_event(
        event_type=EventType.ADVICE_DELIVERED,
        payload={
            "advice": {"body": "b", "refs": []},
            "mode": "framework",
            "delivery": {
                "regime": "grounded",
                "checks": [],
                "grounds": [],
                "fallback": {"bool": False, "reason": ""},
            },
        },
        run_id="r1",
    )
    attempt = _Attempt(
        events=(event,),
        run_ids=("r1",),
        terminal={"r1": "completed"},
        session={},
        runs={},
        metrics={},
        fingerprint=None,
        replay_ok=True,
    )
    check = CheckDef(check_id="c1", kind="advice_delivered", params={"fallback": False})

    result = _check_advice_delivered(attempt, check)

    assert result.passed is True, (
        "fallback=False 明明在 delivery.fallback 里，检查却读到 None 并误判失败"
    )


# --------------------------------------------------------------------------- #
# RVW-21 mcp_check 把 _load_dotenv() 的 tuple 当 dict 用
# --------------------------------------------------------------------------- #


@pytest.mark.known_bug(
    id="RVW-21",
    reason="_load_dotenv 返回 (env, source) 二元组，mcp_check 却把整个元组传给需要 Mapping 的 mcp_servers_from_env",
)
def test_load_dotenv_returns_a_mapping_for_its_consumers() -> None:
    env = _load_dotenv()

    assert hasattr(env, "get"), "_load_dotenv 应返回环境映射，而不是 (env, source) 元组"


# --------------------------------------------------------------------------- #
# RVW-22 demo 场景 4 用错 build_app 关键字 + 替身方法名不符端口
# --------------------------------------------------------------------------- #


def test_demo_scenario_four_matches_build_app_and_propose_port() -> None:
    source = Path(demo.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    params = set(inspect.signature(build_app).parameters)

    bogus: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "build_app":
            bogus.extend(keyword.arg for keyword in node.keywords if keyword.arg not in params)
    assert bogus == [], f"demo 传了 build_app 不认识的关键字参数: {bogus}"

    assert hasattr(demo.NaiveProposer(), "compose"), (
        "ProposePort 要求 compose()，替身却只实现了 propose()"
    )
