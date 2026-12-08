# Architecture

CloudStore is two replicas of one stateless HTTP service plus a shared object
store. The only mutable state inside a container is cluster membership — who is
alive and who leads — and it is deliberately process-local.

```
                    ┌──────────────────────────────┐
   HTTP :8000 ─────►│ node 1  NODE_ID=1  PRIO=10   │────┐
                    │ gunicorn 1w × 16t            │    │
                    └──────────────────────────────┘    │
                    ┌──────────────────────────────┐    │  boto3 / instance role
   HTTP :8001 ─────►│ node 2  NODE_ID=2  PRIO=20   │────┼────────► s3://bucket
                    │ gunicorn 1w × 16t            │    │          documents/<id>/<name>
                    └──────────────────────────────┘    │          meta/<id>.json
                              ▲      │                  │
                     /internal/│      │ heartbeat 2 s    │
                              └──────┘                  │
   nginx :80 ── least_conn ──► node1, node2 ────────────┘   (profile "lb")
```

## 1. Why the application factory

`create_app()` keeps three concerns separate:

1. **Configuration** — `app/settings.py` parses and validates the environment and
   imports nothing from Flask, so `scripts/validate_deployment.py` can reject a bad
   production environment before the web stack is even installed.
2. **Composition** — blueprints are registered in one place, so the route surface
   is readable in a single function.
3. **Process boot** — node identity is initialised and the heartbeat supervisor is
   started once (guarded against Werkzeug's reloader parent process).

## 2. Module boundaries

| Package | May import | Must not import |
|---|---|---|
| `app/distributed` | `app.config`, `requests` | `app.services`, `app.routes` |
| `app/services` | `app.config`, `app.utils` | `app.distributed` |
| `app/routes` | everything above | — |
| `app/utils` | `app.config` | `app.routes`, `app.services` |

The distributed layer never touches documents. That is what lets Student 3 change
the election protocol without risking the upload path, and lets Student 1 change
validation without touching cluster state.

The one intentional cross-reference is `documents.stats`, which reads
`leader_manager` to put cluster numbers next to archive numbers in one response.
It imports lazily inside the view, so `app.services` stays free of a distributed
dependency.

## 3. Request lifecycle

```
before_request  → count /api/* and /upload for the monitoring page
view            → blueprint handler → service → storage
after_request   → X-Served-By, X-Node-Priority, nosniff, Referrer-Policy
errorhandler    → 404/405/413/500 always JSON for /api/*, HTML otherwise
```

`X-Served-By` is the load-balancer proof: two containers, one client, and the
header tells you which one answered.

## 4. Configuration matrix

| Variable | Node 1 | Node 2 | Meaning |
|---|---|---|---|
| `NODE_ID` | 1 | 2 | identity in frames and metadata |
| `NODE_PRIORITY` | 10 | 20 | Bully comparison |
| `PEERS` | `http://cloudstore-node2:5000` | `http://cloudstore-node1:5000` | the **other** node only |
| `PEER_PRIORITIES` | `…node2…=20` | `…node1…=10` | required; a missing entry is fatal |
| `INTERNAL_TOKEN` | same | same | shared secret for `/internal/*` |
| `S3_BUCKET` | same | same | the shared state |
| `STORAGE_BACKEND` | `s3` | `s3` | `local` only for development |

`Settings.validate()` enforces all of it, including "every peer has a priority"
and "production is not using the local mirror with a placeholder token".

## 5. Storage layout

```
s3://<bucket>/
├── documents/
│   └── doc_ab12cd34ef56/
│       └── quarterly-report.pdf        # original bytes, AES256
└── meta/
    └── doc_ab12cd34ef56.json           # metadata record
```

```json
{
  "id": "doc_ab12cd34ef56",
  "name": "Q4 report",
  "filename": "quarterly-report.pdf",
  "extension": ".pdf",
  "content_type": "application/pdf",
  "size_bytes": 184320,
  "uploaded_at": "2026-12-08T14:02:11Z",
  "object_key": "documents/doc_ab12cd34ef56/quarterly-report.pdf",
  "bucket": "cloudstore-…",
  "storage": "s3",
  "etag": "9b2cf5…",
  "encryption": "AES256",
  "description": "…",
  "category": "Reports",
  "uploaded_by_node": "2"
}
```

The document id is in the key, so two concurrent uploads of `report.pdf` cannot
collide. `head_object` runs before the metadata write, so the record never
describes an object that is not there.

## 6. Distributed state model

`NodeState` holds one lock and one copy of every fact:

| Field | Written by | Read by |
|---|---|---|
| `node_id`, `priority` | boot | everywhere |
| `role`, `leader_id`, `leader_priority` | `become_leader`, `follow` | `/api/leader`, UI |
| `term` | `next_term`, `set_term`, `become_leader`, `follow` | stale-frame guards |
| `election_state` | election + heartbeat | UI, stalled-election recovery |
| `last_heartbeat` | heartbeat send/receive | failure detection |
| `peers{alive, last_seen, priority}` | `mark_peer_seen/dead` | cluster view |
| `messages` (deque, 250) | `log_message` | monitoring page |
| counters | `before_request`, upload | monitoring page |

Terms are monotonic: every contest increments, and a frame with a lower term is
rejected. `(priority, node_id)` breaks ties, so the winner is deterministic even
if both nodes contest the same term.

## 7. Election protocol details

```
handle_election(candidate, priority, term)
  ├─ I am the live leader        → re-assert term (>= incoming), announce, reply OK
  ├─ my priority is higher       → adopt term, run_election() in a thread, reply OK
  ├─ equal priority, my id >     → reply OK
  └─ otherwise                   → reply NO
```

Three subtle behaviours, each with a test:

* **Term adoption before competing.** If node 2 adopts term 5 and then announces
  term 5, node 1 (which started at 5) accepts it. Without the adoption both sides
  reject each other and the cluster hangs in `waiting`.
* **Re-assertion above the challenge.** A live leader answering a contest at term
  9 must announce at term ≥ 9, otherwise the challenger discards the very frame
  that settles it.
* **Escalation cooldown.** 400 ms, so two threads cannot turn one suspicion into
  an election storm. It is consulted only when a higher peer exists — checking it
  before membership could make the top node wait for an announcement that will
  never come.

## 8. Failure model

| Failure | Detected by | Reaction | Result |
|---|---|---|---|
| Leader container stops | follower's heartbeat age > 6 s + probe | ELECTION, no OK, become leader | survivor serves everything |
| Leader process hangs | same | same | same |
| One heartbeat packet lost | probe shows `role: leader` | reset clock | no election (avoids false positives) |
| Follower stops | leader's POST fails | mark peer dead | leader continues alone |
| Leader restarts | boot sync, priority 20 > 10 | BOOT_TAKEOVER, new term | node 2 leads again |
| Election never converges | `ELECTION_TIMEOUT` 8 s | re-run contest | recovers |
| EC2 host dies | nothing (both containers gone) | — | **not tolerated** |
| Link between containers fails | both keep serving | both may claim leadership briefly | split brain, closed by the term guard |

## 9. Concurrency model

* Gunicorn: `--workers 1 --threads 16`. One worker because election state is
  process-local; 16 threads because uploads are I/O-bound (S3 latency).
* `NodeState`: single `RLock`; snapshot methods copy under the lock so no view can
  observe a half-applied transition.
* Uploads: no shared request state; each call allocates its document id at the
  start and streams its own file object.
* Local backend metadata writes: temp file + `os.replace`, so a concurrent reader
  never sees a partial JSON record.
* Logging: one handler configured once; botocore and urllib3 are quieted.

## 10. Security boundaries

| Boundary | Control |
|---|---|
| Public pages/API | no auth by design (course scope), security headers set |
| `/internal/*` | `X-Internal-Token` (constant-time compare), optional CIDR allow-list, 403 at Nginx |
| `/api/election/start`, `/api/admin/*` | `X-Admin-Token`; 403 at Nginx |
| S3 | private bucket, block-public-access, AES256 enforced by policy, presigned GET only |
| Credentials | never in code, image or compose file; instance profile only |
| Filenames | path separators stripped, control chars removed, length capped |
| Downloads | S3 mode refuses `/content`; the bucket stays private |

## 11. Frontend architecture

Server-rendered shells + client-side data. Each page has exactly one script that
owns its DOM; every network call goes through `static/js/api.js`, which centralises
error handling, toasts, formatting (`bytes`, `relativeTime`, `clock`) and the
shell's instance poller. There is no CDN dependency: the console renders inside a
container with restricted egress.

Polling intervals are chosen per page: dashboard 8 s, monitoring 3 s, sidebar 5 s.

## 12. Deliberate non-goals

* No database. The assignment forbids it, and S3 metadata is sufficient.
* No authentication system. Adding one would not serve the graded objectives and
  would obscure the distributed behaviour during the demo.
* No second Availability Zone. Documented as the limit of the deployment.
* No simulated nodes. Two processes, two identities, real HTTP frames.