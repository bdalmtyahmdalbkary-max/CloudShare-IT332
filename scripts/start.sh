#!/usr/bin/env bash
# Start CloudStore locally, without Docker.
#
# Use this for a quick look at the UI. The assignment's demonstration runs the two
# containers instead (docker compose up -d), because leader election needs two
# independent processes.
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
if [ ! -d .venv ]; then
  echo "==> creating virtual environment"
  "$PYTHON" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

echo "==> installing dependencies"
pip install --quiet --upgrade pip
pip install --quiet -r requirements-dev.txt

if [ ! -f .env ]; then
  echo "==> no .env found, copying .env.example"
  cp .env.example .env
  echo "    edit .env to set S3_BUCKET before a real deployment"
fi

# No bucket configured: run on the local mirror so the UI works immediately.
export STORAGE_BACKEND="${STORAGE_BACKEND:-local}"
export NODE_ID="${NODE_ID:-1}"
export NODE_PRIORITY="${NODE_PRIORITY:-10}"
export NODE_PORT="${NODE_PORT:-5000}"

echo "==> CloudStore node ${NODE_ID} (priority ${NODE_PRIORITY}) on http://localhost:${NODE_PORT}"
exec "$PYTHON" run.py