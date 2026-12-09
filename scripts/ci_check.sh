#!/usr/bin/env bash
# 一键 CI 预演（D-038）：本地 docker 里跑"公开树 + CI 同款命令"。
# 排查环境差异问题先跑这个再下结论——它就是 GitHub CI 的本地等价物。
#
#   前置：docker desktop 在跑
#   用法：bash scripts/ci_check.sh
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="ghcr.io/astral-sh/uv:python3.11-bookworm"
SIM="$(mktemp -d)/ci-sim"

echo "==> 克隆公开树（本地私有内容 docs/scripts/data 天然不在其中）"
git clone --no-hardlinks -q "$REPO" "$SIM"
git -C "$SIM" rev-parse --short HEAD

echo "==> ubuntu 容器：uv sync --frozen + CI 同款门禁"
MSYS_NO_PATHCONV=1 docker run --rm \
  -v "$(cygpath -w "$SIM" 2>/dev/null || echo "$SIM"):/repo" \
  -w /repo --entrypoint /bin/sh "$IMAGE" -c '
    uv sync --frozen --dev -q
    echo "-- ruff --" && uv run ruff check src tests
    echo "-- pytest（全量离线，llm 已排除）--" && uv run pytest -q tests
'

echo "==> 清理 $SIM"
rm -rf "$SIM"
echo "CI 预演通过：本地改动可以推送了。"
