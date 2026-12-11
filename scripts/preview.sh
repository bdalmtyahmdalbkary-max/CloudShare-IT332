#!/usr/bin/env bash
# Start the CloudShare dashboard for preview/demo purposes.
#
# Runs ONE process that serves the dashboard and intercepts S3 in-process (moto),
# so there is exactly one listening port. A separate emulator port made the
# platform preview proxy forward to the emulator and show raw S3 XML instead of
# the page.
#
# Production is unaffected: the container uses the real AWS endpoint and the EC2
# instance role. This script is preview-only and is not part of the image.
#
# Why the environment is scrubbed: the sandbox exports a PYTHONPATH pointing at a
# shared site-packages with a partially installed Flask, which would shadow the
# project virtualenv.
set -euo pipefail
cd "$(dirname "$0")/.."

unset PYTHONPATH
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1

if [[ -x ".venv/bin/python" ]]; then
  PYTHON=".venv/bin/python"
else
  PYTHON="python3"
fi

if ! "$PYTHON" - <<'PY' >/dev/null 2>&1
import flask, boto3, moto  # noqa: F401
PY
then
  echo "Installing preview dependencies (Flask, boto3, moto)…"
  "$PYTHON" -m pip install --quiet --upgrade pip
  "$PYTHON" -m pip install --quiet -r requirements.txt -r requirements-dev.txt
fi

exec "$PYTHON" scripts/preview_lab.py