#!/usr/bin/env bash
# Send simultaneous uploads through each node to prove threaded concurrency.
#
#   docker compose up -d
#   ./scripts/test_concurrency.sh 10
#
# Every response is expected to be HTTP 200 with a distinct document id. Any
# duplicate id, or any non-200, means the pipeline shared state between requests.
set -euo pipefail

COUNT="${1:-10}"
BASE="${BASE:-http://localhost:8000}"

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

echo "==> sending $COUNT concurrent uploads to $BASE"

for i in $(seq 1 "$COUNT"); do
  BODY="payload-$i-$(date +%s%N)"
  printf '%s' "$BODY" > "$WORKDIR/file-$i.txt"
  curl -s -o "$WORKDIR/out-$i.json" -w '%{http_code}\n' \
    -F "file=@$WORKDIR/file-$i.txt" \
    -F "category=Other" \
    "$BASE/upload" > "$WORKDIR/code-$i.txt" &
done

wait

FAILED=0
for i in $(seq 1 "$COUNT"); do
  CODE="$(cat "$WORKDIR/code-$i.txt")"
  if [ "$CODE" != "200" ]; then
    echo "  upload $i -> HTTP $CODE"
    FAILED=$((FAILED + 1))
  fi
done

python3 - "$WORKDIR" "$COUNT" <<'PY'
import json, sys, pathlib
workdir, count = sys.argv[1], int(sys.argv[2])
ids = []
for index in range(1, count + 1):
    payload = json.loads(pathlib.Path(f"{workdir}/out-{index}.json").read_text())
    if payload.get("success"):
        ids.append(payload["document"]["id"])
print(f"  accepted  : {len(ids)}")
print(f"  unique ids: {len(set(ids))}")
if len(set(ids)) != len(ids):
    print("[FAIL] duplicate document ids — uploads overwrote each other")
    raise SystemExit(1)
print("[PASS] every concurrent upload produced its own document")
PY

if [ "$FAILED" -gt 0 ]; then
  echo "[FAIL] $FAILED request(s) did not return 200" >&2
  exit 1
fi

echo "==> stored documents as reported by the other node"
curl -fsS "${SECOND_BASE:-http://localhost:8001}/api/documents" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(f"  node 2 sees {d[\"count\"]} documents")'