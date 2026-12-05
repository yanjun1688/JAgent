"""启动 HTTP 服务：`python -m jagent.api`

这是产品的唯一入口（没有 CLI）：
    python -m jagent.api            # 默认 http://127.0.0.1:8021
    JAGENT_PORT=9000 python -m jagent.api
    JAGENT_HOST=0.0.0.0 python -m jagent.api   # Linux 服务器部署对外暴露

环境变量：
    JAGENT_DATA_DIR   数据目录（默认 data/v8_http，内含 events.db / artifacts/ / ws/）
    JAGENT_HOST       绑定地址（默认 127.0.0.1；对外暴露改 0.0.0.0，本服务无鉴权，勿裸奔公网）
    JAGENT_PORT       监听端口（默认 8021）
    JAGENT_LLM_*      接模型时用；不配则用模板/规则（离线可跑）
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

_DOTENV_SOURCE = "<not loaded>"


def _load_dotenv() -> dict[str, str]:
    """读 .env（CWD → 仓库根，找到第一个为止），返回合并后的环境映射。

    不装 python-dotenv：产品只需要 KEY=VALUE，注释与空行跳过即可。
    环境变量优先于文件，避免部署时被仓库里的文件覆盖。
    来源另存到 `_DOTENV_SOURCE` 写进启动日志——`.env` 找不到时是"没配"而不是
    "读了个空文件"，两种静默降级必须可区分（RVW-21：消费者拿到的是 Mapping）。
    """
    global _DOTENV_SOURCE
    merged = dict(os.environ)
    candidates = (
        ("cwd", Path.cwd() / ".env"),
        ("repo", Path(__file__).resolve().parents[2] / ".env"),
    )
    for _source, candidate in candidates:
        if not candidate.is_file():
            continue
        # utf-8-sig：`.env` 常带 BOM，用 utf-8 读会把首行键名读成 `\ufeffLLM_API_KEY`，
        # 于是 `LLM_API_KEY` 取不到、`from_env` 静默返回 None（模型永远连不上）。
        for line in candidate.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            merged.setdefault(key, value)
        _DOTENV_SOURCE = str(candidate)
        return merged
    _DOTENV_SOURCE = "<unset：没有找到 .env，全部依赖真实环境变量>"
    return merged


def _probe(model: Any) -> tuple[bool, str]:
    """起服务前试一次模型。返回 (是否可用, 失败原因)。

    失败原因要带出来：只写"模型不可用"会让"没读 .env"和"读到了但连不上"
    看起来一样（用户现场就踩过这个）。原因里的密钥先过统一脱敏。
    """

    try:
        model.complete(system="只回答一个词。", prompt="ok", temperature=0.0)
        return True, ""
    except Exception as exc:
        from ..logsupport import redact

        detail = redact(f"{type(exc).__name__}: {exc}").strip()
        return False, detail[:200] or type(exc).__name__


def _missing_model_keys(env: dict[str, str]) -> list[str]:
    """缺哪几组模型配置（按规范键名报，不报值）。"""

    from ..agent.model import API_KEY_ENVS, BASE_URL_ENVS, MODEL_ENVS

    groups = (
        ("LLM_BASE_URL", BASE_URL_ENVS),
        ("LLM_API_KEY", API_KEY_ENVS),
        ("LLM_MODEL_NAME", MODEL_ENVS),
    )
    return [label for label, names in groups if not any(env.get(name, "").strip() for name in names)]


def main() -> None:
    import uvicorn

    from ..adapters.mcp import mcp_servers_from_config
    from ..config import load_mcp_servers
    from .app import STATIC_FILE, UI_DIST, create_app
    from .logsink import attach, attach_daily_file

    root = os.environ.get("JAGENT_DATA_DIR", "data/v8_http")
    host = os.environ.get("JAGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("JAGENT_PORT", "8021"))
    env = _load_dotenv()
    env_source = _DOTENV_SOURCE

    model = None
    model_state = "template"
    model_note = ""
    shadowed: list[str] = []
    try:
        from ..agent.model import (
            API_KEY_ENVS,
            BASE_URL_ENVS,
            DISABLE_THINKING_ENVS,
            MAX_TOKENS_ENVS,
            MODEL_ENVS,
            TIMEOUT_ENVS,
            from_env,
        )

        # 同名真实环境变量优先于 .env（部署纪律）。本地踩坑时最常见的就是
        # shell / IDE 里残留一个空值或旧值，把 .env 挡住了——把名字报出来。
        shadowed = [
            name
            for name in (
                *BASE_URL_ENVS,
                *API_KEY_ENVS,
                *MODEL_ENVS,
                *TIMEOUT_ENVS,
                *MAX_TOKENS_ENVS,
                *DISABLE_THINKING_ENVS,
            )
            if os.environ.get(name, "").strip()
        ]
        candidate = from_env(env)
        if candidate is None:
            missing = _missing_model_keys(env)
            model_note = f"（缺 {', '.join(missing) or '模型配置'}）"
        else:
            ok, reason = _probe(candidate)
            if ok:
                model = candidate
                model_state = f"on:{candidate.model}"
                model_note = f" @ {candidate.base_url}"
            else:
                model_note = f"（探测失败：{reason}）"
    except Exception as exc:  # 模型层没装好也要能起服务，降级为模板
        model = None
        model_note = f"（模型层异常：{type(exc).__name__}）"

    # MCP 是工具层的外部工具源：服务清单来自 config/mcp.toml，key 走 .env；
    # 连不上就跳过，缺 key 警告后整体关闭，不影响服务启动。
    mcp_servers = mcp_servers_from_config(load_mcp_servers(), env)
    application = create_app(root=root, model=model, mcp_servers=mcp_servers)
    app_obj = application.state.jagent

    # 日志出口（/api/logs）：root INFO 起，uvicorn 以 log_config=None 启动，
    # 访问线/错误线沿 propagate 流进 sink，控制台仍走 stderr。
    detach_logs = attach(application.state.log_sink)
    # 文件落盘（用户排障用，按天滚动）：面板日志仍在内存窗口，重启即丢；
    # 排查历史问题看 <data>/logs/jagent.log（保留 14 天）。
    log_dir = Path(root) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = attach_daily_file(log_dir / "jagent.log")
    log = logging.getLogger(__name__)
    mcp_note = f"{len(app_obj.mcp_tools)} tools / {len(mcp_servers)} servers" if mcp_servers else "off"
    ui_mode = "ui-admin/dist" if (UI_DIST / "index.html").is_file() else f"fallback（{STATIC_FILE.name}）"
    # 启动面（部署三件套的可见性）：绑的地址、.env 从哪读的、数据根绝对路径、
    # 面板模式——任何一项不符合预期，启动日志第一行就能看见。
    log.info(
        "JAgent 已启动 http://%s:%d (model=%s%s, shell覆盖=%s, mcp=%s, data=%s, env=%s, ui=%s, logs=%s)",
        host,
        port,
        model_state,
        model_note,
        ",".join(shadowed) or "无",
        mcp_note,
        Path(root).resolve(),
        env_source,
        ui_mode,
        log_dir / "jagent.log",
    )
    try:
        uvicorn.run(application, host=host, port=port, log_config=None, log_level="info")
    finally:
        detach_logs()
        file_handler.close()


if __name__ == "__main__":
    main()
