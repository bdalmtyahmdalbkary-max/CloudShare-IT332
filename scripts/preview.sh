#!/usr/bin/env bash
# Start the CloudShare console for preview/demo purposes.
#
# Boots a local S3-compatible endpoint (moto) on 9100, creates the bucket, then
# runs the Flask node in the foreground on $PORT. Application code is unchanged:
# only S3_ENDPOINT_URL differs from a real EC2 deployment.
set -euo pipefail
cd "$(dirname "$0")/.."

# Prefer the project virtualenv so the preview works even when the caller's PATH
# does not already point at an interpreter with Flask installed.
if [[ -x ".venv/bin/python" ]]; then
  PYTHON=".venv/bin/python"
else
  PYTHON="python3"
fi

PORT="${PORT:-5000}"
BUCKET="${S3_BUCKET:-cloudshare-it332-lab}"
ENDPOINT="http://127.0.0.1:9100"

# moto accepts any value; the default provider chain reads them from here.
export AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:-testing}"
export AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:-testing}"
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"

if ! curl -fsS -o /dev/null "$ENDPOINT" 2>/dev/null; then
  "$PYTHON" -m moto.server -p 9100 >/tmp/cloudshare-moto.log 2>&1 &
  for _ in $(seq 1 60); do
    curl -fsS -o /dev/null "$ENDPOINT" 2>/dev/null && break
    sleep 0.5
  done
fi

"$PYTHON" - "$ENDPOINT" "$BUCKET" <<'PY'
import sys
import boto3

endpoint, bucket = sys.argv[1], sys.argv[2]
client = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1")
try:
    client.head_bucket(Bucket=bucket)
except Exception:
    client.create_bucket(Bucket=bucket)
print(f"bucket ready: {bucket}")
PY

export ENVIRONMENT="${ENVIRONMENT:-development}"
export S3_BUCKET="$BUCKET"
export S3_ENDPOINT_URL="$ENDPOINT"
export S3_PREFIX="${S3_PREFIX:-uploads/}"
export NODE_ID="${NODE_ID:-node1}"
export NODE_PRIORITY="${NODE_PRIORITY:-10}"

# A peer is only configured when the operator supplies one; a lone node would
# otherwise spend the demo reporting an unreachable peer.
if [[ -n "${PEERS:-}" ]]; then
  export PEERS
  export PEER_PRIORITIES="${PEER_PRIORITIES:-}"
  export INTERNAL_TOKEN="${INTERNAL_TOKEN:-local-lab-token-not-for-deployment}"
fi

exec "$PYTHON" -m flask --app wsgi run --host 0.0.0.0 --port "$PORT" --reload