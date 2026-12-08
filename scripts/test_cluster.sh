#!/usr/bin/env bash
# Demonstrate leader failover between the two containers (DEMO tests 9-15).
#
#   ./scripts/test_cluster.sh            # full cycle: elect, stop leader, restart
#   ./scripts/test_cluster.sh status     # print the current cluster view
set -euo pipefail

BASE_A="${BASE_A:-http://localhost:8000}"
BASE_B="${BASE_B:-http://localhost:8001}"
COMMAND="${1:-full}"

leader_of() {
  curl -fsS "$1/api/leader" | python3 -c 'import json,sys; print(json.load(sys.stdin)["leader_id"] or "")'
}

show_cluster() {
  echo "--- node 1 (8000) ---"
  curl -fsS "$BASE_A/api/cluster/status" | python3 -m json.tool
  echo "--- node 2 (8001) ---"
  curl -fsS "$BASE_B/api/cluster/status" | python3 -m json.tool
}

case "$COMMAND" in
  status)
    show_cluster
    ;;

  full)
    echo "==> 1. both containers in service"
    echo "    leader reported by node 1: $(leader_of "$BASE_A")"
    echo "    leader reported by node 2: $(leader_of "$BASE_B")"

    LEADER="$(leader_of "$BASE_A")"
    if [ -z "$LEADER" ]; then
      echo "!! no leader yet; wait a few seconds and retry" >&2
      exit 1
    fi

    SURVIVOR=1
    VICTIM="cloudstore-node$LEADER"
    SURVIVOR_BASE="$BASE_A"
    if [ "$LEADER" = "1" ]; then
      SURVIVOR=2
      SURVIVOR_BASE="$BASE_B"
    fi

    echo
    echo "==> 2. stopping the leader: $VICTIM"
    docker stop "$VICTIM"
    echo "    waiting for FAILURE_TIMEOUT_SECONDS + election time..."
    sleep 11

    echo
    echo "==> 3. survivor node $SURVIVOR must now lead"
    NEW_LEADER="$(leader_of "$SURVIVOR_BASE")"
    echo "    leader reported by node $SURVIVOR: $NEW_LEADER"
    if [ "$NEW_LEADER" != "$SURVIVOR" ]; then
      echo "!! expected node $SURVIVOR to lead" >&2
      exit 1
    fi

    echo
    echo "==> 4. survivor still serves the application"
    curl -fsS "$SURVIVOR_BASE/api/health" | python3 -m json.tool
    curl -fsS "$SURVIVOR_BASE/api/documents" > /dev/null && echo "    documents endpoint: OK"

    echo
    echo "==> 5. restarting $VICTIM; node 2 must reclaim leadership"
    docker start "$VICTIM"
    sleep 12

    FINAL_LEADER="$(leader_of "$BASE_A")"
    echo "    leader after recovery: $FINAL_LEADER"
    if [ "$FINAL_LEADER" != "2" ]; then
      echo "!! expected node 2 (priority 20) to win the new election" >&2
      exit 1
    fi

    echo
    echo "==> failover and recovery verified"
    show_cluster
    ;;

  *)
    echo "usage: $0 [full|status]" >&2
    exit 2
    ;;
esac