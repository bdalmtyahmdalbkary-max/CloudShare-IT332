#!/usr/bin/env bash
# Build and start both CloudShare nodes on the shared Docker network.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "No .env found. Copying .env.example -> .env (edit it before real use)."
  cp .env.example .env
fi

# Fail fast on a configuration that would look healthy but behave wrongly.
# Reading .env through Python keeps this check identical to what the app does.
echo "Validating configuration (peers, priorities, timeouts)..."
set -a
# shellcheck disable=SC1091
source .env
set +a

if ! python3 - <<'PY'
import importlib.util
import pathlib
import sys

# Load config.py by path on purpose: importing the `app` package would pull in
# Flask, which only exists inside the image, not on the EC2 host.
path = pathlib.Path("app/config.py").resolve()
spec = importlib.util.spec_from_file_location("cloudshare_config", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

problems = module.Config.validate()
for problem in problems:
    print(f"  - {problem}", file=sys.stderr)
sys.exit(1 if problems else 0)
PY
then
  echo
  echo "Configuration problems found above. Fix .env before starting."
  echo "Hint: PEERS and PEER_PRIORITIES keys must match exactly, e.g."
  echo '  PEERS="http://node2:5000"'
  echo '  PEER_PRIORITIES="http://node2:5000=20"'
  exit 1
fi
echo "Configuration OK."

docker compose up -d --build

echo
echo "Waiting for health checks..."
for _ in $(seq 1 30); do
  healthy=$(docker ps --filter "name=cloudshare-node" --format '{{.Status}}' | grep -c healthy || true)
  if [[ "$healthy" -ge 2 ]]; then
    echo "Both nodes are healthy."
    break
  fi
  sleep 2
done

echo
echo "Node 1 -> http://localhost:8000"
echo "Node 2 -> http://localhost:8001"
echo
curl -s http://localhost:8000/leader || true
echo
curl -s http://localhost:8001/leader || true
echo