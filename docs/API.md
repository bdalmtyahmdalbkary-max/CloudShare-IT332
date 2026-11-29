# API reference

Base URLs: `http://<host>:8000` (node1), `http://<host>:8001` (node2), or `http://<host>` through Nginx.
All responses are JSON and include `X-Served-By` and `X-Node-Priority` headers.

## POST /upload

Uploads one file. Field name must be `file`; `multipart/form-data`.

| Status | Meaning | Body |
|--------|---------|------|
| 201 | Uploaded and verified in S3 | see below |
| 400 | Missing field, empty file, unsafe name | `{error, detail}` |
| 413 | Exceeds `MAX_UPLOAD_MB` | `{error: payload_too_large}` |
| 415 | Extension outside allowlist | `{error: validation_failed, detail}` |
| 500 | Verification mismatch | `{error: verification_failed}` |
| 503 | S3 unreachable or not permitted | `{error: storage_unavailable, reason, detail}` |

A successful upload whose presigned link could not be generated returns **201** with
`download_url: null`, `download_url_available: false` and a `warning` — the object is stored, so the
request must not be reported as failed. Only a failed `put` or `head_object` produces 503.

`reason` is one of `connectivity`, `no_credentials`, `bucket_missing`, `access_denied`, `unknown`.

```json
{
  "status": "uploaded",
  "node": "node1",
  "bucket": "cloudshare-it332-example",
  "object_key": "uploads/20261126T101500Z-9f2c1ab3d4-report.pdf",
  "original_name": "report.pdf",
  "content_type": "application/pdf",
  "size_bytes": 481223,
  "etag": "6f1f0c2a...",
  "encryption": "AES256",
  "verified_in_s3": true,
  "verification": "head_object metadata matched content length",
  "elapsed_ms": 214,
  "uploads_this_process": 7,
  "download_url": "https://...",
  "download_url_available": true
}
```

Allowlist: `.pdf .png .jpg .jpeg .webp .txt .csv .json .md .zip .docx`.

## GET /node/status

```json
{
  "node_id": "node1", "priority": 10, "role": "follower",
  "leader_id": "node2", "term": 3, "election_state": "stable",
  "heartbeat_age_seconds": 0.412, "is_leader": false,
  "peers": {
    "http://node2:5000": {"alive": true, "last_seen": 1764200000.1, "priority": 20}
  }
}
```

`peers` keys are exactly the strings given in `PEERS`, and each entry's `priority` comes from the matching
`PEER_PRIORITIES` entry. If a peer shows `"priority": null`, the Bully comparison for that peer is inert —
fix the environment instead of debugging the algorithm.

## GET /cluster/status

Observer view including the last 50 coordination frames:

```json
{
  "observer": "node1", "leader_id": "node2", "term": 3, "election_state": "stable",
  "heartbeat_interval_seconds": 2, "failure_timeout_seconds": 6,
  "election_timeout_seconds": 10,
  "nodes": [
    {"node_id": "node1", "priority": 10, "role": "follower", "is_local": true, "heartbeat_age_seconds": 0.4},
    {"node_id": "http://node2:5000", "priority": 20, "alive": true, "is_local": false, "last_seen": 1764200000.1}
  ],
  "messages": [
    {"kind": "COORDINATOR", "sender": "node2", "recipient": "*", "term": 3, "at": 1764200000.0}
  ]
}
```

Observed `messages[].kind` values include `BOOT`, `ELECTION`, `OK`, `COORDINATOR`, `HEARTBEAT`,
`HEARTBEAT_TIMEOUT`, `LEADER_UNKNOWN` and `ELECTION_TIMEOUT`. These frames are emitted by the real
`requests` calls between nodes, so this log is the audit trail for the failover demonstration.

## GET /leader

```json
{"leader_id": "node2", "term": 3, "is_local_node": false, "priority": 10}
```

## POST /election/start

Runs the Bully algorithm immediately from this node and waits briefly for the contest to converge, so the
caller normally receives the final coordinator instead of the transient `waiting` state.

| Status | Body | Meaning |
|--------|------|---------|
| 200 | `{status: "completed", leader_id, term, result}` | the cluster converged before the wait expired |
| 202 | `{status: "pending", leader_id, term, result}` | contest still in flight; poll `/leader` |
| 400 | `{error: "no_peers"}` | single-node mode, nothing to elect |

Automatic failover never depends on this endpoint — the heartbeat supervisor calls the same election code
path without any HTTP request.

## POST /internal/election

Request `{term, candidate, priority}` → `{type: "OK", node_id, priority}`. Marks the receiver alive; a
higher-priority receiver also starts its own election.

## POST /internal/ok

Acknowledgement recorded in the message log: `{received: true, at}`.

## POST /internal/coordinator

Request `{term, leader_id, priority}` → `{accepted: true, term}` or `{accepted: false}` when the term is
older than the local view.

## POST /internal/heartbeat

Request `{term, leader_id}` → `{accepted: true, at}`. Refreshes the local heartbeat clock; stale terms are
rejected.

## GET /healthz · GET /readyz

Liveness returns node role and leader. Readiness performs a real `head_bucket` and returns `503` when
storage is unreachable.

## Protected internal routes

Every `/internal/*` request must come from a private address and, when `INTERNAL_TOKEN` is set, include
`X-Internal-Token`. Otherwise the response is `403`.

| Code | Meaning |
|------|---------|
| 403 | wrong token or public source address |
| 404 | unknown route |

## cURL collection

```bash
# leader and health
curl -s localhost:8000/leader | jq
curl -s localhost:8000/cluster/status | jq '.nodes'

# upload + verify
KEY=$(curl -s -F "file=@README.md" localhost:8000/upload | jq -r .object_key)
aws s3api head-object --bucket $BUCKET --key "$KEY"

# force an election
curl -s -X POST localhost:8000/election/start | jq '.result.leader_id'

# rejection paths
curl -s -o /dev/null -w "%{http_code}\n" -F "file=@x.exe" localhost:8000/upload   # 415
: > empty.txt; curl -s -o /dev/null -w "%{http_code}\n" -F "file=@empty.txt" localhost:8000/upload  # 400
```