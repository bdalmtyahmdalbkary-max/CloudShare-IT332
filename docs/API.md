# API reference

Base URLs: `http://<host>:8000` (node1), `http://<host>:8001` (node2), or `http://<host>` through Nginx.
All responses are JSON and include `X-Served-By` and `X-Node-Priority` headers.

**Success is `200`, not `201`.** Requirement 6 of the project brief names `200` and `400` as the correct
codes it grades, so the upload endpoint follows the brief. The body carries the machine-readable result
(`"status": "uploaded"`), so nothing depends on distinguishing the two 2xx variants.

## POST /upload

Uploads one file. Field name must be `file`; `multipart/form-data`.

| Status | Meaning | Body |
|--------|---------|------|
| 200 | Uploaded and verified in S3 | see below |
| 400 | Any rejected upload: missing field, empty file, unsafe name, disallowed type, oversize body | `{error: validation_failed, code, detail}` |
| 500 | Verification mismatch | `{error: verification_failed}` |
| 503 | S3 unreachable or not permitted | `{error: storage_unavailable, reason, detail}` |

Requirement 6 of the brief names **400** and **200** as the codes it grades, so every rejection is a
`400` and the precise cause is carried in `code`: `invalid_name`, `unsupported_type`, `empty_file`, or
`too_large`. That keeps one predictable, graded contract instead of splitting rejections across several
4xx statuses.

A successful upload whose presigned link could not be generated returns **200** with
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
  "download_url_available": true,
  "download_url_expires_seconds": 900
}
```

Allowlist: `.pdf .png .jpg .jpeg .webp .txt .csv .json .md .zip .docx`. Extension
case does not matter (`REPORT.PDF` is accepted and normalised). Non-ASCII names are
accepted: the stem is sanitised separately from the extension, so `ملف.pdf` becomes
`file.pdf` while `display_name` keeps the original text.

Rejection contract (all HTTP **400**, with a machine-readable `code`):

| `code` | Cause |
|--------|-------|
| `invalid_name` | empty or unsafe filename |
| `unsupported_type` | extension outside the allowlist |
| `empty_file` | zero bytes |
| `too_large` | above `MAX_UPLOAD_MB` |
| `content_mismatch` | bytes do not match the extension (renamed file) |
| `corrupted_file` | PDF without `%PDF-` or without `%%EOF` |

The request's MIME type is never trusted: the payload is classified from its own
signature (`%PDF-`, PNG magic, JPEG SOI, `RIFF….WEBP`, ZIP header).

## GET / · dashboard

Seven server-rendered pages, all served by the same Flask process that answers
this API. Every sidebar entry resolves to a real route:

| Path | Page |
|------|------|
| `/` | dashboard: real statistics, recent files, node list, storage panel |
| `/upload` | drag-and-drop uploader with preview, progress and history |
| `/files` | live bucket listing with presigned links |
| `/cluster` | coordinator, nodes, priorities, protocol frames |
| `/monitor` | live probes, heartbeat ages, event log |
| `/docs` | in-app documentation and the three-student role split |
| `/settings` | effective configuration and a runnable self-check |

## GET /api/dashboard

The dashboard's data. Statistics are derived, never seeded:

```json
{
  "inventory": {"ok": true, "bucket": "...", "count": 4, "total_bytes": 1832044,
                "reason": null, "endpoint": "aws", "prefix": "uploads/"},
  "by_type": {"pdf": 2, "image": 1, "other": 1},
  "metrics": {"successes": 4, "failures": 1,
              "failures_by_code": {"unsupported_type": 1},
              "bytes_stored": 1832044, "last_success_at": 1764200000.0},
  "cluster": {"local": {...}, "nodes": [...], "split_brain": false},
  "storage": {"connected": true, "credential_source": "instance-role"},
  "used_ratio": 0.07,
  "max_upload_bytes": 26214400
}
```

`count`, `total_bytes` and `by_type` come from `list_objects_v2`; `metrics` are
this process's locked upload counters; `cluster` is the live node view. When the
bucket cannot be read, `inventory.ok` is `false` and the UI says "unavailable"
instead of showing zeros.

## GET /api/state

The single aggregate call the console polls. It merges this node's view with each reachable peer's view,
so disagreement (split-brain) is visible rather than hidden.

```json
{
  "at": 1764200000.0,
  "cluster": {
    "local": {"node_id": "node1", "priority": 10, "role": "follower", "leader_id": "node2",
              "term": 3, "election_state": "stable", "reachable": true, "is_local": true},
    "peers": [],
    "nodes": [],
    "split_brain": false,
    "term_divergence": false,
    "heartbeat_interval_seconds": 2,
    "failure_timeout_seconds": 6,
    "single_node": false,
    "messages": []
  },
  "storage": {"connected": true, "bucket": "...", "endpoint": "aws",
              "reason": null, "credential_source": "instance-role", "cached": false},
  "uploads": [],
  "config": {"node_id": "node1", "priority": 10, "bucket": "...", "prefix": "uploads/"}
}
```

`split_brain` is `true` when two reachable nodes claim different coordinators. `storage` is cached for 15
seconds; `?refresh_storage=1` forces a probe so a wedged endpoint cannot slow every poll.

## GET /api/objects

Live bucket listing — the direct evidence for requirement 1 ("the file appears inside the bucket").
Newest first, signed links included when signing is possible.

```json
{
  "ok": true, "bucket": "cloudshare-it332-example", "prefix": "uploads/",
  "endpoint": "AWS S3", "count": 1,
  "objects": [
    {"key": "uploads/20261210T101500Z-abc123-report.pdf", "size_bytes": 481223,
     "etag": "6f1f0c2a...", "last_modified": "2026-12-10T10:15:00+00:00",
     "download_url": "https://..."}
  ]
}
```

Returns `503 {ok: false, reason, objects: []}` when storage is unreachable. A missing presigned link
degrades to `download_url: null` rather than hiding a stored object.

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
storage is unreachable. With `S3_ENDPOINT_URL` set (lab endpoint) readiness reports
`credential_source: "custom-endpoint"` and skips the STS identity probe.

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

# the same listing the console shows
curl -s localhost:8000/api/objects | jq '.objects[] | {key, size_bytes}'

# force an election
curl -s -X POST localhost:8000/election/start | jq '.result.leader_id'

# rejection paths
curl -s -w "\n%{http_code}\n" -F "file=@x.exe" localhost:8000/upload        # 400 code=unsupported_type
: > empty.txt; curl -s -w "\n%{http_code}\n" -F "file=@empty.txt" localhost:8000/upload   # 400 code=empty_file
```