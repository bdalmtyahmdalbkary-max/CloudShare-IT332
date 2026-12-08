# API Reference

Base URL in the demo: `http://<ec2-ip>:8000` (node 1) or `:8001` (node 2).
Both nodes expose the identical API and share one bucket.

Every response carries:

```
X-Served-By: 1 | 2
X-Node-Priority: 10 | 20
X-Content-Type-Options: nosniff
```

---

## POST /upload — official endpoint

The endpoint named by the assignment. `200` on success, `400` for **any** invalid
request, with a precise `code`.

```bash
curl -i -F "file=@report.pdf" -F "category=Reports" http://localhost:8000/upload
```

**200**

```json
{
  "success": true,
  "message": "Document uploaded successfully",
  "url": "https://bucket.s3.amazonaws.com/documents/doc_ab12…/report.pdf?X-Amz-…",
  "url_available": true,
  "document": {
    "id": "doc_ab12cd34ef56",
    "name": "report.pdf",
    "filename": "report.pdf",
    "extension": ".pdf",
    "size_bytes": 184320,
    "uploaded_at": "2026-12-08T14:02:11Z",
    "category": "Reports",
    "object_key": "documents/doc_ab12cd34ef56/report.pdf",
    "bucket": "cloudstore-yourname-2026",
    "storage": "s3",
    "etag": "9b2cf5…",
    "encryption": "AES256",
    "uploaded_by_node": "2",
    "url": "…",
    "url_available": true,
    "served_by": "2"
  },
  "verification": "head_object confirmed the stored object matches the uploaded byte count",
  "elapsed_ms": 214
}
```

**400** variants (all HTTP 400 on this endpoint, distinguished by `code`):

| `code` | Meaning |
|---|---|
| `missing_file` | no multipart field named `file` |
| `empty_file` | 0-byte upload |
| `file_too_large` | over `MAX_UPLOAD_MB` (also when Flask rejects the body) |
| `unsupported_file_type` | extension not in the allow-list |
| `missing_extension` | no extension at all |
| `invalid_filename` | name had no usable characters |

```json
{ "success": false, "error": "validation_failed", "code": "empty_file",
  "message": "The file is empty (0 bytes)." }
```

**503** when storage is unusable: `{ "error": "storage_unavailable", "reason":
"no_credentials" | "access_denied" | "connectivity" | "bucket_missing" }`.

---

## POST /api/upload — UI endpoint

Same pipeline, REST semantics: `201` on success, `400`/`413`/`415` for the precise
failure, `503` for storage.

```bash
curl -i -F "file=@photo.png" -F "name=Site photo" -F "category=Media" \
     -F "description=Inspection" http://localhost:8000/api/upload
```

---

## GET /api/documents

Query parameters: `q` (name, description, category, id), `category`,
`extension` (e.g. `.pdf`), `from`, `to` (ISO dates).

```bash
curl -s "http://localhost:8000/api/documents?q=report&category=Reports" | python3 -m json.tool
```

```json
{
  "success": true,
  "count": 1,
  "documents": [
    { "id": "doc_ab12cd34ef56", "name": "report.pdf", "filename": "report.pdf",
      "description": "", "category": "Reports", "extension": ".pdf",
      "content_type": "application/pdf", "size_bytes": 184320,
      "size_display": "180.0 KB", "uploaded_at": "2026-12-08T14:02:11Z",
      "storage": "s3", "uploaded_by_node": "2" }
  ],
  "filters": { "q": "report", "category": "Reports", "extension": "", "from": "", "to": "" }
}
```

---

## GET /api/documents/&lt;id&gt;

```json
{
  "success": true,
  "document": {
    "…": "all list fields plus",
    "object_key": "documents/doc_ab12cd34ef56/report.pdf",
    "bucket": "cloudstore-yourname-2026",
    "etag": "9b2cf5…",
    "encryption": "AES256",
    "storage_location": "s3://cloudstore-yourname-2026/documents/doc_ab12cd34ef56/report.pdf",
    "url": "…", "url_available": true,
    "download_url": "…", "download_url_available": true,
    "link_expires_in_seconds": 900
  }
}
```

`404` `document_not_found`, `400` `invalid_id` for a malformed id.

---

## GET /api/documents/&lt;id&gt;/link

`?disposition=inline|attachment` (default `inline`). A fresh URL every call;
nothing is cached, so links always expire.

```json
{ "success": true, "id": "doc_ab12…", "url": "https://…", "expires_in_seconds": 900,
  "disposition": "inline", "served_by": "1" }
```

---

## GET /api/documents/&lt;id&gt;/verify

Second, independent read of the object. This is the endpoint to use as evidence
during the demo.

```json
{ "success": true, "document_id": "doc_ab12…", "bucket": "…",
  "object_key": "documents/doc_ab12…/report.pdf",
  "size_bytes": 184320, "metadata_size_bytes": 184320, "size_matches": true,
  "etag": "9b2cf5…", "encryption": "AES256",
  "storage_location": "s3://…", "verified_at": "2026-12-08T14:05:00Z" }
```

---

## GET /api/documents/&lt;id&gt;/content — local mirror only

Serves bytes in `STORAGE_BACKEND=local`. In S3 mode it returns **403**
`download_via_presigned_url` on purpose: the bucket is private and bytes must not
transit the application.

---

## DELETE /api/documents/&lt;id&gt;

```json
{ "success": true, "message": "Document deleted", "id": "doc_ab12…",
  "object_removed": true, "served_by": "1" }
```

`object_removed: false` means the metadata was removed but the object deletion
failed; the response then carries a `warning` about lifecycle cleanup.

---

## GET /api/stats

```json
{
  "success": true,
  "summary": {
    "total_documents": 6, "total_bytes": 48213, "total_display": "47.1 KB",
    "uploaded_today": 6,
    "categories": { "Reports": 2, "Contracts": 1, "Invoices": 1,
                    "Research": 1, "Media": 0, "Other": 1 },
    "extensions": { "TXT": 3, "CSV": 1, "MD": 1, "PNG": 1 },
    "largest_document": { "id": "doc_…", "filename": "photo.png",
                          "size_bytes": 24102, "size_display": "23.5 KB" },
    "storage_limit_mb": 25, "bucket": "cloudstore-…", "backend": "s3"
  },
  "activity": [ { "id": "…", "filename": "…", "category": "Reports",
                  "size_display": "1.2 KB", "uploaded_at": "…",
                  "uploaded_by_node": "2" } ],
  "cluster": { "node_id": "1", "priority": 10, "role": "follower",
               "leader_id": "2", "leader_priority": 20, "term": 4,
               "election_state": "stable", "alive_members": 2, "total_members": 2 },
  "storage_status": { "connected": true, "backend": "s3", "bucket": "…",
                      "credential_source": "instance-role" },
  "served_by": "1", "generated_at": "2026-12-08T14:06:00"
}
```

---

## Health

```bash
curl -s localhost:8000/api/health | python3 -m json.tool   # 200, never touches S3
curl -i localhost:8000/api/ready                            # 200 or 503
```

`/api/health` → `{ "status": "ok", "node_id": "1", "role": "leader",
"leader_id": "2", "election_state": "stable", "uptime_seconds": 412 }`

`/api/ready` → `{ "status": "ready", "node_id": "1", "storage": { …, "connected": true } }`
with HTTP `503` and `"status": "degraded"` when the bucket is unreachable.

---

## Cluster

### GET /api/node/status

The node's own view, including peers, term, election state, heartbeat age,
counters and its effective timers. This is also the endpoint peers call to
disambiguate a lost heartbeat.

### GET /api/cluster/status

```json
{
  "node_id": "1", "priority": 10, "role": "follower",
  "leader_id": "2", "leader_priority": 20, "term": 4,
  "election_state": "stable", "heartbeat_age_seconds": 0.8,
  "leader_changed_ago_seconds": 132.4,
  "members": [
    { "node_id": "1", "priority": 10, "role": "follower", "alive": true, "local": true, "url": "self" },
    { "node_id": "2", "priority": 20, "role": "leader",   "alive": true, "local": false, "url": "http://cloudstore-node2:5000" }
  ],
  "peers": [ { "url": "…", "node_id": "2", "priority": 20, "role": "leader",
               "term": 4, "reachable": true, "last_seen_seconds_ago": 0.4,
               "heartbeat_age_seconds": 0.3 } ],
  "alive_members": 2, "total_members": 2,
  "split_brain_risk": true,
  "split_brain_note": "Two nodes cannot form a majority. …",
  "single_node": false
}
```

### GET /api/leader

```json
{ "leader_id": "2", "leader_priority": 20, "term": 4, "is_local_node": false,
  "election_state": "stable", "node_id": "1", "priority": 10 }
```

### GET /api/monitoring

One round trip for the monitoring page: `status`, `cluster`, `storage`, `summary`,
`activity`, `messages`, `heartbeat` (interval/timeouts/running), `counters`,
`watched_at`.

### GET /api/messages?limit=20

```json
{ "messages": [
  { "kind": "HEARTBEAT", "sender": "2", "recipient": "http://cloudstore-node1:5000",
    "detail": "sent", "term": 4, "at": 1796768706.28 },
  { "kind": "COORDINATOR", "sender": "2", "recipient": "1", "detail": "accepted",
    "term": 4, "at": 1796768640.11 }
] }
```

### POST /api/election/start — operator action

Requires `X-Admin-Token`. `200` when converged, `202` when still waiting, `400`
`no_peers` in single-node mode, `401` without the token.

```bash
curl -s -X POST -H "X-Admin-Token: $ADMIN_TOKEN" localhost:8000/api/election/start
```

---

## Internal frames (private network only)

All require `X-Internal-Token`; optional `INTERNAL_ALLOWED_CIDRS` restricts the
source address. Nginx refuses `/internal/*` with 403.

### POST /internal/heartbeat

```json
{ "term": 4, "leader_id": "2", "priority": 20 }
→ { "accepted": true, "at": 1796768706.28, "term": 4 }
```

Stale term → `{ "accepted": false, "reason": "stale_term" }`.

### POST /internal/election

```json
{ "term": 5, "candidate": "1", "priority": 10 }
→ { "type": "OK", "node_id": "2", "priority": 20, "term": 5 }
```

`type` is `OK` (escalate or defer) or `NO` (sender outranks me).

### POST /internal/coordinator

```json
{ "term": 5, "leader_id": "2", "priority": 20 }
→ { "accepted": true, "term": 5 }
```

Rejections: `stale_term`, `weaker_claim`.

```bash
# Manual frame, for inspecting the protocol by hand:
curl -s -X POST localhost:8001/internal/election \
  -H "X-Internal-Token: $INTERNAL_TOKEN" -H "Content-Type: application/json" \
  -d '{"term":9,"candidate":"1","priority":10}' | python3 -m json.tool
```

---

## Operator helpers

| Endpoint | Header | Behaviour |
|---|---|---|
| `POST /api/admin/seed` | `X-Admin-Token` | creates 3 real sample documents if the archive is empty; `created: 0` otherwise |
| `GET /api/admin/check/<id>` | `X-Admin-Token` | same evidence as `/verify`, for scripts |
| `GET /api/admin/token-help` | — | explains which header to send (no secret) |

---

## Error envelope

All JSON errors share one shape:

```json
{ "success": false, "error": "storage_unavailable", "reason": "access_denied",
  "message": "The instance role is not allowed to use this bucket; check the IAM policy." }
```

| Status | `error` values |
|---|---|
| 400 | `validation_failed`, `missing_file`, `invalid_id`, `invalid_filter`, `no_peers` |
| 401 | `unauthorized` |
| 403 | `forbidden`, `storage_forbidden`, `download_via_presigned_url` |
| 404 | `document_not_found`, `not_found` |
| 413 | `payload_too_large` |
| 500 | `internal_error`, `verification_failed` |
| 503 | `storage_unavailable`, `link_unavailable` |