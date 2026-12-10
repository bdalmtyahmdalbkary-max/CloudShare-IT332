# CloudStore — Distributed Cloud File Management System

**IT332 · Distributed Systems and Cloud Computing · Final Project**

CloudStore is a cloud-native document platform. Files are stored in **Amazon S3**,
served by **two independent Flask containers** that elect a leader with the **Bully
algorithm** and detect failures with **heartbeats**, behind an optional **Nginx**
load balancer. Metadata lives in the bucket, so a file uploaded through one node
is immediately visible through the other.

> Verified status of this repository: the application, the S3 code path (against a
> mocked endpoint), the Bully protocol, the heartbeat supervisor and the API
> contracts are covered by **102 passing automated tests**. The Docker, EC2 and
> live-bucket steps require an AWS account and a Docker host and must be executed
> on your machine — see [docs/COMPLIANCE.md](docs/COMPLIANCE.md) for an honest
> per-requirement status table.

---

## 1. Project introduction

A single-page-style administrative console backed by a real Flask REST API:

* upload documents and get a **presigned URL** in the response;
* browse, search, filter and inspect stored documents;
* verify that a document really exists in the bucket (`head_object`);
* monitor the cluster: node roles, priorities, terms, heartbeat ages and the
  coordination log of ELECTION / OK / COORDINATOR frames;
* kill the leader container and watch the survivor take over automatically;
* restart it and watch it reclaim leadership with its higher priority.

## 2. Objectives

1. Implement the mandatory `POST /upload` endpoint with boto3 → S3.
2. Prove secure AWS access with an **IAM Role / instance profile** and no keys.
3. Package the app in Docker and understand host↔container port mapping.
4. Deploy on Ubuntu EC2 with correct Security Groups.
5. Run **two independent containers** and elect a leader with the Bully algorithm.
6. Serve concurrent requests with multithreading and correct HTTP status codes.
7. Document the system, the roles and the demonstration.
8. Prepare for the live demo and the oral discussion.
9. Clean up AWS resources afterwards (bonus marks for Nginx load balancing).

## 3. Official course requirements → implementation

| # | Requirement (IT332) | Where it is implemented |
|---|---|---|
| 1 | Flask app with `/upload` using boto3, returning a link | `app/routes/upload.py`, `app/services/s3_service.py` |
| 2 | S3 bucket + IAM Role on EC2, no access keys in code | `iam/`, `scripts/aws_provision.sh`, README §11 |
| 3 | Dockerfile + port mapping `-p 8000:5000` | `Dockerfile`, `docker-compose.yml`, README §13 |
| 4 | Deploy on Ubuntu EC2 + Security Groups | `docs/DEPLOYMENT.md`, `scripts/ec2_bootstrap.sh` |
| 5 | Two containers + Bully leader election + fault tolerance | `app/distributed/{node,bully,heartbeat}.py` |
| 6 | Concurrency + validation + correct status codes | `Dockerfile` (16 threads), `app/utils/validators.py`, tests |
| 7 | README with run steps and the three students' roles | this file, §26 |
| 8 | Live demo + oral Q&A (no slides) | `DEMO_GUIDE.md`, `ORAL_QA.md` |
| 9 | Submit code + Dockerfile + README, then clean up AWS | `CLEANUP.md` |
| 10 | Bonus: load balancing (Nginx) | `nginx/nginx.conf`, `scripts/verify_nginx.py` |

## 4. System architecture

```
                     ┌───────────────────────────────┐
   browser  ────────►│  container node 1  :5000      │──┐
                     │  NODE_ID=1  PRIORITY=10       │  │
                     └───────────────────────────────┘  │   boto3 (instance role)
                     ┌───────────────────────────────┐  ├──────────►  s3://BUCKET
   browser  ────────►│  container node 2  :5000      │──┘            ├── documents/<id>/<name>
                     │  NODE_ID=2  PRIORITY=20       │               └── meta/<id>.json
                     └───────────────────────────────┘
                              ▲   │
                /internal/*   │   │  ELECT ION → OK → COORDINATOR
                (token)       └───┘  heartbeat every 2 s, timeout 6 s

   optional:  nginx :80  ── least_conn ──►  node1 + node2   (Docker profile "lb")
```

Detailed design, module boundaries and failure model: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 5. Technology stack

| Layer | Choice |
|---|---|
| Language | Python 3.12 |
| Web | Flask 3 (Application Factory), Blueprints, Gunicorn 1 worker × 16 threads |
| Cloud | Amazon S3 (private, AES256), EC2 Ubuntu, IAM Role + instance profile, boto3 |
| Containers | Docker, Docker Compose (bridge network, health checks, restart policy) |
| Distributed | Bully election over HTTP, heartbeat supervisor, monotonic terms, `RLock` |
| Frontend | Jinja2 templates, hand-written CSS design system, vanilla JS (no CDN) |
| Proxy | Nginx `least_conn`, retries, `/internal` blocked |
| Tests | Pytest, Flask test client, moto (S3), threaded concurrency |

## 6. Project structure

```
CloudStore/
├── app/
│   ├── __init__.py            # application factory, error handlers, headers
│   ├── config.py              # Flask view of the environment
│   ├── settings.py            # parsing + validation rules (no Flask import)
│   ├── distributed/           # node state, Bully, heartbeat, read models
│   ├── routes/                # upload.py, documents.py, monitoring.py
│   ├── services/              # s3_service.py, document_service.py
│   ├── utils/                 # validators.py, security.py, logger.py
│   ├── templates/             # base, dashboard, documents, document, monitoring,
│   │                          # architecture, 404, partials (macros)
│   └── static/                # css/app.css, js/{api,dashboard,documents,
│                              # document,monitoring}.js, images/favicon.svg
├── docs/                      # ARCHITECTURE, API, DEPLOYMENT, COMPLIANCE,
│                              # DEMO, ORAL_EXAM
├── iam/                       # least-privilege policy + EC2 trust policy
├── nginx/nginx.conf
├── scripts/                   # start, cluster tests, AWS provision, verification
├── tests/                     # 104 tests
├── Dockerfile · docker-compose.yml · requirements*.txt · pytest.ini
├── run.py · .env.example
└── README.md · DEMO_GUIDE.md · ORAL_QA.md · CLEANUP.md · FINAL_AUDIT_REPORT.md
```

## 6b. Prerequisites

| Tool | Version used | Needed for |
|---|---|---|
| Python | 3.12 (3.10+ works) | running the app and the test suite |
| pip + venv | bundled with Python | isolated dependency install |
| Docker Engine | 24+ with the Compose v2 plugin | building the image and running the two containers |
| AWS CLI | v2 | provisioning, verification and cleanup scripts |
| An AWS account | free tier is enough | the real S3 bucket, IAM role and EC2 instance |
| EC2 | Ubuntu 22.04 LTS, `t3.small` | the deployment target |
| nginx | optional, 1.24+ | the bonus load-balancing profile (the Docker image supplies it) |

Local-only development needs Python and nothing else: without `S3_BUCKET` the app
uses its filesystem mirror. Docker and AWS are only required for the graded
deployment steps.

## 6c. Python environment setup

```bash
git clone <your-repository-url> CloudStore
cd CloudStore

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python3 --version                  # expect 3.10 or newer
```

The virtual environment is what keeps this project's pins from changing the
system interpreter. `.venv/` is ignored by Git.

## 6d. Dependency installation

```bash
pip install --upgrade pip
pip install -r requirements.txt            # runtime: Flask, boto3, requests, ...
pip install -r requirements-dev.txt        # tests: pytest, moto
```

`requirements.txt` is the exact set the container installs, so a local run and
the image behave the same. `requirements-dev.txt` adds only test tooling and is
never copied into the image.

Verify the environment before going further:

```bash
python3 -c "import flask, boto3; print(flask.__version__, boto3.__version__)"
python3 -m pytest -q                       # 104 passed
```

## 7. Application modules

| Module | Responsibility |
|---|---|
| Dashboard `/` | Real aggregates, upload form, recent uploads, cluster tiles, storage health |
| Documents `/documents` | Search, category/type filters, table, copy-link, delete |
| Document detail `/documents/<id>` | Metadata record, S3 location, presigned links, verify, delete |
| Monitoring `/monitoring` | Cluster state, peer table, coordination log, heartbeat vitals |
| Architecture `/architecture` | Request path, Bully message flow, topology, failure model |

Every number on every page comes from `/api/*`; nothing is hardcoded and no card
is a static placeholder.

## 8. API documentation

Full request/response reference: [docs/API.md](docs/API.md).

| Method | Path | Purpose | Status codes |
|---|---|---|---|
| POST | `/upload` | **Official** upload endpoint | 200, 400 |
| POST | `/api/upload` | UI upload (precise REST semantics) | 201, 400, 413, 415, 503 |
| GET | `/api/documents` | List + `q`, `category`, `extension`, `from`, `to` | 200, 400, 503 |
| GET | `/api/documents/<id>` | Metadata + inline/download links | 200, 400, 404, 503 |
| GET | `/api/documents/<id>/link` | Fresh presigned URL | 200, 400, 404, 503 |
| GET | `/api/documents/<id>/verify` | `head_object` proof | 200, 404, 503 |
| GET | `/api/documents/<id>/content` | Local-mirror download only | 200, 403, 404 |
| DELETE | `/api/documents/<id>` | Remove object + metadata | 200, 400, 404, 503 |
| GET | `/api/stats` | Dashboard aggregates | 200, 503 |
| GET | `/api/health` · `/api/ready` | Liveness · readiness | 200 · 200/503 |
| GET | `/api/monitoring` | Everything the monitor page needs | 200 |
| GET | `/api/node/status` · `/api/cluster/status` · `/api/leader` | Cluster views | 200 |
| GET | `/api/messages` | Coordination frames | 200 |
| POST | `/api/election/start` | Force a contest (`X-Admin-Token`) | 200/202, 400, 401 |
| POST | `/internal/heartbeat` · `/internal/election` · `/internal/coordinator` | Node-to-node frames | 200, 400, 401, 403 |
| POST | `/api/admin/seed` | Fill an empty archive with real objects | 200, 401, 503 |
| GET | `/api/admin/check/<id>` | Independent existence proof | 200, 404, 503 |

## 9. File upload workflow

```
POST /upload (multipart/form-data, field "file")
  1. measure the body yourself (never trust Content-Length)
  2. validate: name present → size > 0 → size ≤ MAX_UPLOAD_MB
     → sanitise name (strip paths, control chars) → extension allow-list
  3. upload_fileobj → documents/<doc_id>/<safe_name>  (AES256)
  4. head_object → stored size must equal uploaded size, else roll back
  5. put_object  → meta/<doc_id>.json  (JSON metadata record)
  6. generate_presigned_url → 15-minute read link
  7. respond 200 with the document record and the link
```

Metadata is written **after** verification, so every listed document is a stored
document. A presign failure never fails an upload that already succeeded — it is
reported as `url_available: false` instead, so the user does not upload twice.

## 10. S3 integration

```bash
python3 scripts/verify_upload_s3.py --base http://localhost:8000
```

The script uploads a marker file through `/upload`, then calls `head_object`
**directly with boto3** and prints size, content type, encryption and ETag. That
second read is the evidence the examiner should be shown.

Key layout and metadata schema: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#5-storage-layout).

## 11. IAM configuration

Three files, one purpose: the application must never hold a credential.

```bash
# 1. Create the bucket, policy, role and instance profile
./scripts/aws_provision.sh cloudstore-yourname-2026 us-east-1

# 2. Attach the profile to the instance
aws ec2 associate-iam-instance-profile \
  --instance-id i-0123456789abcdef0 \
  --iam-instance-profile Name=CloudStoreEC2Profile

# 3. Prove the role is in use (on the EC2 host)
aws sts get-caller-identity
```

`iam/ec2-s3-least-privilege.json` grants only `ListBucket` on the bucket and
`Put/Get/DeleteObject` under `documents/*` and `meta/*`, plus
`sts:GetCallerIdentity` for the health probe. It **denies** any `PutObject`
without `AES256` and any request over plain HTTP.

## 12. Docker configuration

```dockerfile
RUN useradd --create-home --uid 10001 cloudstore   # unprivileged runtime
CMD ["gunicorn", "--workers", "1", "--threads", "16", "--bind", "0.0.0.0:5000", "run:app"]
HEALTHCHECK CMD curl -fsS http://127.0.0.1:5000/api/health
```

`--workers 1` is a correctness requirement, not a tuning choice: election state
lives in the process, so a second worker would hold a different view of the
cluster. Concurrency comes from the 16 threads.

## 13. Port mapping

```
ports:
  - "8000:5000"     # node 1: HOST 8000  →  CONTAINER 5000
  - "8001:5000"     # node 2: HOST 8001  →  CONTAINER 5000
```

The container **always** listens on 5000 (Gunicorn's bind). Only the host port
differs, which is why both containers can run the same image with the same
internal port. `-p 8000:5000` therefore means "reachable at
`http://<instance-ip>:8000`, delivered to port 5000 inside the container".

## 14. Running two containers

```bash
cp .env.example .env

# Set at minimum:
#   ENVIRONMENT=production
#   STORAGE_BACKEND=s3
#   S3_BUCKET=cloudstore-yourname-2026
#   INTERNAL_TOKEN=<openssl rand -base64 32>
#   ADMIN_TOKEN=<another strong secret>

docker compose up -d --build
docker compose ps
curl -s localhost:8000/api/health | python3 -m json.tool
curl -s localhost:8001/api/health | python3 -m json.tool
python3 scripts/verify_cluster.py
```

Expected: node 2 (priority 20) is the coordinator, both nodes agree on the term,
and both report the same document count.

## 15. Bully algorithm

Priorities: node 1 = 10, node 2 = 20.

```
1. Survivor suspects the coordinator  (heartbeat age > 6 s, confirmed by a probe)
2. POST /internal/election  {term, candidate, priority}  → higher-priority peers
3. Higher peer replies {"type": "OK"} and runs its own contest
4. Highest live node receives no OK
5. POST /internal/coordinator {term, leader_id, priority} → every peer
6. Peers accept only if the term is not stale
```

Guards against the two classic bugs:

* a **live leader re-asserts** its term instead of yielding to a stale challenge,
  so booting a node cannot steal leadership;
* `handle_coordinator` **rejects stale terms** and, on an equal term, the weaker
  `(priority, node_id)` pair, so an old announcement cannot overwrite newer state.

## 16. Heartbeat

Every 2 s the leader posts `/internal/heartbeat` to its peer. A follower that has
seen no heartbeat for 6 s does one thing before accusing the leader: it calls
`GET /api/node/status` on the peer. If the peer still reports `role: leader`, the
clock is reset rather than triggering a false election.

## 17. Leader election and 18. Fault tolerance

```
T0    node 2 leads, node 1 follows
T0+2  last heartbeat accepted
T0+8  node 1: heartbeat age 6 s → probe fails → HEARTBEAT_TIMEOUT
T0+8  node 1: ELECTION to node 2 → connection error → no OK
T0+8  node 1: become_leader(term+1) → COORDINATOR (peer unreachable)
      → node 1 serves every request; uploads continue against the same bucket
T1    node 2 restarts: boot sync sees leader=1 with priority 10 < 20
      → BOOT_TAKEOVER → new election → node 2 announces COORDINATOR → leads again
```

**Two-node split brain.** With two nodes there is no majority. If the network
between containers fails while both are alive, each can believe it leads for one
round trip. The term guard closes the window; a third node would remove it
entirely. This is documented, not hidden.

**Host failure.** Two containers on one EC2 instance give *container-level* fault
tolerance. If the instance dies, both containers die. Host-level tolerance needs
a second instance in another Availability Zone.

## 19. Partial failure

The interesting case: the API answers, but S3 does not. CloudStore keeps the two
independent and reports them separately — `/api/health` stays `200` (the process
is alive), `/api/ready` returns `503` with `storage.reason`, the dashboard shows
"Storage Unavailable", and uploads return `503` with a specific reason
(`connectivity`, `no_credentials`, `access_denied`, `bucket_missing`) instead of a
generic 500. That distinction is what makes partial failure diagnosable.

## 20. Multithreading

One Gunicorn worker, 16 threads. Shared cluster state is guarded by a single
re-entrant lock in `NodeState`; logging is thread-safe; every upload gets a fresh
`uuid4`-derived document id, so concurrent uploads of the same filename produce
distinct keys (`documents/doc_a/…`, `documents/doc_b/…`).

```bash
./scripts/test_concurrency.sh 10      # 10 simultaneous uploads
python3 -m pytest tests/test_concurrency.py -q
```

Expected: all 200, all ids unique, and node 2 sees the same total.

## 21. Error handling

| Status | When |
|---|---|
| 200 | `/upload` success (official contract) |
| 201 | `/api/upload` success (resource created) |
| 400 | missing file, empty file, bad extension (official), malformed id |
| 401 | missing/invalid internal or operator token |
| 403 | source not allowed on `/internal/*`; local download in S3 mode |
| 404 | unknown document or page |
| 413 | oversized body on `/api/upload` |
| 415 | unsupported extension or MIME mismatch on `/api/upload` |
| 500 | unexpected server error (no internal detail leaked) |
| 503 | storage unreachable, credentials missing, bucket absent |

## 22. Nginx load balancing (bonus)

```bash
docker compose --profile lb up -d
python3 scripts/verify_nginx.py --requests 12
```

`least_conn` distributes to whichever node has fewer active connections.
`/internal/` and `/api/admin/` are refused with 403 at the edge. `X-Served-By`
and `X-Node-Priority` are surfaced on every response.

**Load balancing ≠ leader election.** The balancer spreads traffic; the election
chooses the coordinator. The follower still serves uploads and reads — it is not a
hot standby.

## 23. Automated testing

```bash
pip install -r requirements-dev.txt
python3 -m pytest -q            # 104 passed
python3 -m pytest tests/test_s3.py -q   # real boto3 code path via moto
```

Covered: upload contract, missing/empty/oversized/invalid files, traversal
sanitisation, document CRUD, search/filter, presigned links, S3 put/head/list/
presign/delete, election escalation, stale-term rejection, leader re-assertion,
boot takeover, heartbeat timeout, probe rescue, stalled-election retry,
concurrency, internal-token security, cross-node visibility, page rendering.

Unit tests use a mocked S3 endpoint. They are **not** proof of a live deployment;
`scripts/verify_upload_s3.py` is. See [docs/COMPLIANCE.md](docs/COMPLIANCE.md).

## 24. EC2 deployment

Full procedure with real commands: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

```bash
ssh -i key.pem ubuntu@<public-ip> 'bash ~/cloudstore/scripts/ec2_bootstrap.sh'
cd ~/cloudstore && cp .env.example .env && nano .env
docker compose up -d --build
python3 scripts/verify_cluster.py && python3 scripts/verify_upload_s3.py
```

Security Group inbound: `22` (your IP), `8000`, `8001`, and `80` for the bonus.

## 25. Live demonstration

[DEMO_GUIDE.md](DEMO_GUIDE.md) — 20 tests, each with purpose, exact command,
expected output and what to explain.

## 26. Student responsibilities

| | Student 1 — Flask & documents | Student 2 — AWS & containers | Student 3 — distributed & UI |
|---|---|---|---|
| Owns | `app/routes`, `app/services`, `app/utils/validators.py`, `tests/test_upload.py`, `test_documents.py`, `test_validation.py` | `app/services/s3_service.py`, `Dockerfile`, `docker-compose.yml`, `iam/`, `scripts/aws_*`, `scripts/ec2_bootstrap.sh`, `docs/DEPLOYMENT.md` | `app/distributed/*`, `app/templates/*`, `app/static/*`, `nginx/`, `scripts/test_cluster.sh`, `scripts/verify_*`, `tests/test_election.py`, `test_heartbeat.py`, `test_concurrency.py` |
| Explains | factory, blueprints, `/upload`, validation, status codes | S3 keys, presign, IAM role vs keys, port mapping, Security Groups | Bully, heartbeat, split brain, partial failure, load balancing |
| Must also know | the S3 write path and why metadata is in S3 | the election protocol and how failure is detected | the upload pipeline and the IAM policy |

Everyone must be able to run the whole demo, not just their module. Individual
questions are in [ORAL_QA.md](ORAL_QA.md#individual-examination-questions).

## 27. Oral examination

[ORAL_QA.md](ORAL_QA.md) — distributed systems, AWS, Docker, Flask, S3 security
and Nginx, plus a per-student question set.

## 28. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `503 no_credentials` | instance profile missing | attach `CloudStoreEC2Profile`, then `aws sts get-caller-identity` |
| `503 access_denied` | policy bucket name mismatch | re-render the policy with your bucket (`scripts/aws_provision.sh`) |
| Upload returns `400 unsupported_file_type` | extension not allowed | check `Config.ALLOWED_EXTENSIONS` |
| Both nodes claim leadership | stale term or split brain | check `docker logs cloudstore-node1` for `REJECT`; the term guard should settle it |
| Node 1 never becomes leader | peer URL wrong | `PEERS` must be the **other** node's hostname:port |
| `Refusing to start in production with configuration problems` | placeholder token or local backend in prod | read the logged problems; run `scripts/validate_deployment.py` |
| Port already in use | host port taken | change `8000`/`8001` on the left side of the mapping |
| Node 2 restarts but does not lead | 12 s not elapsed | boot sync + election takes up to `ELECTION_TIMEOUT` |

## 29. AWS cleanup

[CLEANUP.md](CLEANUP.md). Do this **immediately** after the discussion: an idle
`t3.small` plus a small bucket still costs money, and the bucket keeps billing for
stored bytes and requests.

```bash
./scripts/cleanup.sh              # stops containers only
./scripts/cleanup.sh --aws --dry-run --bucket B --instance-id i-xxx   # preview
./scripts/cleanup.sh --aws --bucket B --instance-id i-xxx             # execute
```

`--dry-run` prints every AWS call without changing anything. The script verifies
the bucket's region, refuses an instance whose `Name` tag is not `cloudstore`,
removes object **versions** before deleting a versioned bucket, waits for
termination, and never deletes IAM resources (it prints those commands instead).

---

### Quick local preview (no AWS)

```bash
pip install -r requirements-dev.txt
python3 run.py            # http://localhost:5000, local storage mirror
```

With no `S3_BUCKET` set, CloudStore uses `instance/storage/` with the **same key
layout** as the bucket. It is a development mirror, not a mock: the identical
service code runs, so what you see locally is what runs on EC2. The UI says
`LOCAL (dev mirror)` so this is never mistaken for a cloud deployment.