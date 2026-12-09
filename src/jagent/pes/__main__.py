"""PES 服务启动器：`python -m jagent.pes`。

环境变量与 V8 的启动器同名（`JAGENT_HOST` / `JAGENT_PORT` / `JAGENT_DATA_DIR`），
但数据根默认 `data/pes`，与 V8 的 `data/v8_http` 分开（D-PES-010）。
"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from .wiring import build_pes, create_app


def main() -> None:
    host = os.environ.get("JAGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("JAGENT_PORT", "8021"))
    data_dir = Path(os.environ.get("JAGENT_PES_DATA_DIR") or os.environ.get("JAGENT_DATA_DIR") or "data/pes")
    if data_dir.name == "v8_http":
        data_dir = data_dir.parent / "pes"

    app = build_pes(data_dir)
    print(
        f"[jagent-pes] bind={host}:{port} data={data_dir.resolve()} "
        f"capabilities={len(app.catalog)} model={app.model_name or 'none'}",
        flush=True,
    )
    uvicorn.run(create_app(app), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
