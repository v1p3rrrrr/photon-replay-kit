#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p burst

if [ ! -x .venv/bin/python ]; then
  echo "[1/2] Creating .venv and installing numpy, tifffile, pillow..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet numpy tifffile pillow
fi

echo "[2/2] Starting PhotonCamera Replay Studio..."
exec .venv/bin/python replay_gui.py