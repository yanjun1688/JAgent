"""PES 服务启动器：`python -m jagent.pes`。"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from .wiring import build_pes, create_app


def main() -> None:
    host = os.environ.get("JAGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("JAGENT_PORT", "8021"))
    data_dir = Path(os.environ.get("JAGENT_PES_DATA_DIR") or os.environ.get("JAGENT_DATA_DIR") or "data/pes")

    app = build_pes(data_dir)
    print(
        f"[jagent-pes] bind={host}:{port} data={data_dir.resolve()} model={app.model_name or 'none'}",
        flush=True,
    )
    uvicorn.run(create_app(app), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
