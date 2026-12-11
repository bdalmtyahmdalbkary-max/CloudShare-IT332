#!/usr/bin/env bash
# End-to-end cluster check: leader, priorities, failure detection, re-election, recovery.
set -euo pipefail

NODE1=${NODE1:-http://localhost:8000}
NODE2=${NODE2:-http://localhost:8001}
SAMPLE=${1:-""}

hr() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }

# python3 is the portable interpreter name; plain "python" is often absent.
json() { python3 -c "import json,sys;print(json.load(sys.stdin)$1)"; }

hr "1. Both nodes reachable"
curl -fsS "$NODE1/healthz"; echo
curl -fsS "$NODE2/healthz"; echo

hr "2. Current leader"
curl -fsS "$NODE1/leader"; echo
curl -fsS "$NODE2/leader"; echo

hr "3. Peer priorities are actually configured"
# A null priority here means the Bully comparison is inert and every node
# would elect itself. This is the single most important pre-check.
PEERS_JSON=$(curl -fsS "$NODE1/node/status")
echo "$PEERS_JSON" | json "['peers']"
if echo "$PEERS_JSON" | grep -q '"priority": null'; then
  echo "FAIL: at least one peer has no priority. Fix PEER_PRIORITIES in .env."
  exit 1
fi
echo "OK: every peer has a numeric priority."

hr "4. Cluster view from node1"
curl -fsS "$NODE1/cluster/status"; echo

if [[ -n "$SAMPLE" ]]; then
  hr "5. Upload $SAMPLE to node1"
  curl -fsS -F "file=@${SAMPLE}" "$NODE1/upload"; echo
fi

hr "6. Stop the leader container (node2 by default)"
docker stop cloudshare-node2 >/dev/null
echo "Waiting for the failure timeout..."
for _ in $(seq 1 15); do
  leader=$(curl -fsS "$NODE1/leader" | json "['leader_id']" 2>/dev/null || echo "")
  if [[ "$leader" == "node1" ]]; then
    echo "Re-election complete: node1 is now coordinator."
    break
  fi
  sleep 1
done
curl -fsS "$NODE1/leader"; echo
curl -fsS "$NODE1/cluster/status"; echo

hr "7. Restart node2 (rejoins as follower)"
docker start cloudshare-node2 >/dev/null
sleep 3
curl -fsS "$NODE2/cluster/status"; echo

hr "8. Distribution check through Nginx (if started with --profile bonus)"
if curl -fsS http://localhost/healthz >/dev/null 2>&1; then
  for _ in 1 2 3 4; do
    curl -s -o /dev/null -D - "http://localhost/healthz" | grep -i '^x-served-by' || true
  done

  hr "9. Nginx must not expose coordination frames publicly"
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST http://localhost/internal/heartbeat \
    -H 'Content-Type: application/json' -d '{}' || true)
  if [[ "$code" == "403" ]]; then
    echo "OK: /internal/heartbeat returns 403 through the balancer."
  else
    echo "FAIL: expected 403 from Nginx, got $code — coordination frames are reachable."
    exit 1
  fi
else
  echo "Nginx profile not running; skipping checks 8 and 9."
fi

hr "Done"