#!/usr/bin/env bash
# netbond 吊销灯态分叉校验一键复跑。
# 自动准备 .venv（安装 backend/requirements.txt），随后运行 scripts/run_all.py。
# 透传参数给 run_all.py，例如：bash scripts/run_all.sh 02
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${NETBOND_PYTHON:-$ROOT/.venv/bin/python}"

if [ ! -x "$PY" ]; then
  echo "[run_all] 未发现 $PY，创建虚拟环境并安装后端依赖..."
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install --quiet --upgrade pip
  "$ROOT/.venv/bin/pip" install --quiet -r "$ROOT/backend/requirements.txt"
fi

cd "$ROOT"
exec "$PY" "$ROOT/scripts/run_all.py" "$@"
