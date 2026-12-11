# CloudShare — Distributed Cloud-Native File Sharing System

**IT332 · Distributed Systems and Cloud Computing — final project**

Two independent Flask nodes run in separate Docker containers on one Ubuntu EC2 host. Files are
uploaded to a private Amazon S3 bucket through boto3 with an EC2 IAM Role (no keys in code), and the
nodes elect a coordinator with the **Bully algorithm**, detect leader failure through **heartbeats**,
and re-elect automatically.

> The system ships a **server-rendered Arabic (RTL) dashboard** served by the same Flask process
> (`http://<host>:8000/`). It has seven real pages — لوحة التحكم · رفع الملفات · الملفات المرفوعة ·
> الأنظمة الموزعة · مراقبة النظام · التوثيق · الإعدادات — showing the elected coordinator, every node
> with its Bully priority, the real ELECTION/OK/COORDINATOR/HEARTBEAT frames, upload proof, live bucket
> statistics and a drag-and-drop uploader, so the whole demonstration happens on one screen instead of
> in terminal scrollback.

---

## 1. Project title

CloudShare — Distributed Cloud-Native File Sharing System (Flask · boto3 · Amazon S3 · EC2 · Docker ·
Bully leader election · multithreading).

## 2. Project overview

`cloudshare/` contains a Flask application that uploads validate-then-verify files to S3, a two-node
Docker deployment with a shared bridge network, a real Bully implementation over HTTP, a heartbeat
supervisor that triggers unattended re-election, an optional Nginx load balancer, an automated test
suite, and the operations scripts required for a live demonstration.

## 3. Problem statement

A single-node file service is a single point of failure: if its process dies, uploads stop. Students need
a working demonstration that compute can be replicated behind one logical service, that shared storage
decouples bytes from processes, and that a coordination layer can detect a dead coordinator and restore
service automatically — without human intervention and without long-lived cloud credentials.

## 4. Project objectives

1. Implement a validated, threaded `/upload` endpoint backed by real S3 with metadata-verified success.
2. Run two isolated containers on one host and let them communicate over a Docker bridge.
3. Implement the Bully algorithm with real ELECTION / OK / COORDINATOR messages.
4. Detect leader failure with heartbeats and re-elect automatically within a bounded window.
5. Eliminate hardcoded AWS credentials by using an EC2 IAM Role with least-privilege permissions.
6. Prove every claim with a test, a command, and observed output.

## 5. System architecture

```
Browser ──► (optional) Nginx :80 ──► cloudshare-net ──► node1 :5000   node2 :5000
                                                        │              │
                                                        └──── HTTP ────┘
                                                               │
                                                        EC2 instance role
                                                               │
                                                        S3 private bucket
```

* Frontend traffic: `8000 → node1:5000`, `8001 → node2:5000` (host → container mapping).
* Coordination traffic: `node1` ↔ `node2` over service-name DNS inside `cloudshare-net`, never published.
* Data plane: both nodes write to the same bucket and prefix; the object key is globally unique.

## 6. Technologies used

Python 3.12, Flask 3, Gunicorn (1 worker × 16 threads — see §19), boto3, botocore, requests, pytest,
Docker, Docker Compose, Nginx (bonus), AWS EC2 Ubuntu 22.04, Amazon S3, IAM.

## 7. Requirements

* Docker Engine 24+ with the Compose plugin.
* An AWS account with permission to create S3 buckets, IAM roles and EC2 instances.
* Python 3.12 for running the tests outside Docker.
* Outbound HTTPS from EC2 to S3 (or an S3 gateway VPC endpoint).

## 8. Installation

```bash
git clone <repository-url> cloudshare
cd cloudshare
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# then edit .env: S3_BUCKET and a real INTERNAL_TOKEN
openssl rand -hex 32        # paste this into INTERNAL_TOKEN
```

`ENVIRONMENT=production` is the default in `.env.example`, and in that mode the app **refuses to start**
if `S3_BUCKET` is not a legal bucket name, if peers have no `PEER_PRIORITIES`, or if `INTERNAL_TOKEN` is a
placeholder or shorter than 32 characters. Set `ENVIRONMENT=development` for local single-node work: it
logs the same problems as warnings and still serves.

`requirements.txt` pins the runtime set (Flask, Gunicorn, boto3, requests, python-dotenv).
`requirements-dev.txt` adds pytest on top of it and is only needed to run the tests — pytest is not
installed in the container image.

## 9. Local execution

Without Docker (single node, for development only):

```bash
export FLASK_APP=wsgi:app
export ENVIRONMENT=development      # warns instead of refusing to boot
export S3_BUCKET=cloudshare-it332-example   # your bucket name, not a literal from this file
export NODE_ID=node1 NODE_PRIORITY=10
flask run --host 0.0.0.0 --port 5000
```

Single-node mode has no peers, so it starts as its own coordinator. The election endpoints respond but
cannot demonstrate failover; use Docker for that.

## 10. Docker setup

```bash
chmod +x scripts/*.sh
./scripts/start.sh              # builds the image, starts both nodes, waits for health
docker compose ps
docker compose logs -f node1
```

Manual equivalent:

```bash
docker build -t cloudshare-node:latest .
docker compose up -d
```

The image runs Gunicorn with `--workers 1 --threads 16`, binds `0.0.0.0:5000`, runs as UID 10001, and
declares a `curl /healthz` health check every 15 s.

**Why exactly one worker process.** Election state lives in Python memory. With `--workers 2` the two
processes would each hold a *different* view of who the leader is, and the same container would answer
two different node ids depending on which worker got the request — a fake cluster that looks correct
in a browser and collapses under questioning. One process with 16 threads keeps a single authoritative
`NodeState` while still serving 16 concurrent uploads. Replication is achieved by running **two
containers**, not by forking workers.

## 11. Docker networking

`docker-compose.yml` defines the user-defined bridge `cloudshare-net`. Both services join it, so Docker
DNS resolves `node1` and `node2`. Port mapping is only for operator access:

| Service | Host port | Container port | Purpose |
|---------|-----------|----------------|---------|
| node1 | 8000 | 5000 | operator/API access |
| node2 | 8001 | 5000 | operator/API access |
| internal | — | 5000 | node-to-node only, not published |

Because the containers share a single bridge, membership is static: peers are supplied via `PEERS`
and their Bully priorities via `PEER_PRIORITIES`. A production system would use service discovery or
a registry.

### Environment contract

| Variable | Example | Meaning |
|----------|---------|---------|
| `ENVIRONMENT` | `production` | `production` refuses to boot on invalid config; `development` only warns |
| `NODE_ID` | `node1` | identity reported in headers and election frames |
| `NODE_PRIORITY` | `10` | this node's Bully priority |
| `PEERS` | `http://node2:5000` | comma-separated peer base URLs |
| `PEER_PRIORITIES` | `http://node2:5000=20` | **required** priority per peer, key must match the `PEERS` entry exactly |
| `INTERNAL_TOKEN` | `openssl rand -hex 32` | shared secret for `/internal/*`; required whenever peers exist, ≥ 32 chars in production |
| `HEARTBEAT_INTERVAL_SECONDS` | `2` | leader → follower beat period |
| `FAILURE_TIMEOUT_SECONDS` | `6` | silence that counts as suspected failure (≥ 2 × interval) |
| `ELECTION_TIMEOUT_SECONDS` | `10` | upper bound for one contest before recovery re-runs it |
| `S3_BUCKET` | `cloudshare-it332-example` | target bucket; must be a legal S3 name, never hardcoded in code |
| `S3_PREFIX` | `uploads/` | key prefix the IAM policy is scoped to |
| `MAX_UPLOAD_MB` | `20` | hard size ceiling |

`PEERS` keys and `PEER_PRIORITIES` keys must match character for character. If a peer has no priority,
the Bully comparison has nothing to compare and the higher node never wins — `Config.validate()` therefore
refuses to boot with peers configured and priorities missing.

The bucket name exists in exactly two places: the `S3_BUCKET` environment variable and the IAM policy
Resource ARNs. Nothing in `app/` contains a bucket literal, so pointing the deployment at a different
bucket is a configuration change, not a code change.

## 12. AWS S3 setup

```bash
BUCKET=cloudshare-it332-example  # example only; must match S3_BUCKET in .env and the IAM policy
aws s3api create-bucket --bucket "$BUCKET" --region us-east-1
aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

Keep Block Public Access **on**. Downloads use a 15-minute presigned URL generated server-side, so no
object is ever anonymously readable.

### 12.1 Running the storage path without an AWS account (lab / rehearsal)

`S3_ENDPOINT_URL` points the same boto3 code at any S3-compatible service. Empty means real AWS S3, which
is what EC2 uses; setting it changes no application code and no IAM behaviour.

```bash
pip install -r requirements-dev.txt      # moto is test-only, never in the image
python -m moto.server -p 9100 &          # an S3 API on loopback

export AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing   # throwaway lab values
export S3_ENDPOINT_URL=http://127.0.0.1:9100
export S3_BUCKET=cloudshare-it332-lab
aws --endpoint-url "$S3_ENDPOINT_URL" s3api create-bucket --bucket "$S3_BUCKET"
python -m flask --app wsgi run --port 5000
```

Then the console at `http://localhost:5000/` uploads, verifies and lists exactly as it does against AWS.
`python scripts/verify_storage.py` automates the full proof (15 checks) including an independent
`head_object` and a presigned read. Say clearly in the discussion that only the storage *backend* was
substituted, never the code path.

The IAM role is irrelevant to this mode on purpose: lab endpoints authenticate with the throwaway values
above, and those values exist only in your shell, never in the repository or the image.

## 13. IAM Role setup

```bash
aws iam create-role --role-name CloudShareEC2S3Role \
  --assume-role-policy-document '{
    "Version":"2012-10-17",
    "Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},
                  "Action":"sts:AssumeRole"}]}'

aws iam put-role-policy --role-name CloudShareEC2S3Role \
  --policy-name CloudShareLeastPrivilege \
  --policy-document file://iam/ec2-s3-least-privilege.json

aws iam create-instance-profile --instance-profile-name CloudShareEC2Profile
aws iam add-role-to-instance-profile \
  --instance-profile-name CloudShareEC2Profile --role-name CloudShareEC2S3Role
```

The policy grants `ListBucket` on the bucket and `PutObject/GetObject/DeleteObject` on
`uploads/*` only, and denies any `s3:*` call made without TLS. **No access key is created.**

### 13.1 The bucket placeholder must be replaced first

`iam/ec2-s3-least-privilege.json` is a **template, not a finished policy**. It contains the literal token
`BUCKET_NAME_PLACEHOLDER` in **four** places, and until all four are replaced the policy does not describe
your bucket — attaching it would grant nothing, or worse, point at an unrelated bucket.

In this documentation `cloudshare-it332-example` is only a **marked example**. Your real bucket will have a
different name; use the exact name you created in §12 everywhere.

In the table below `BUCKET_NAME` stands for the bucket **name string** — it is not an environment
variable. The environment variable is always `S3_BUCKET`.

| Where | ARN form | Why |
|-------|----------|-----|
| `ListOnlyThisBucket` | `arn:aws:s3:::BUCKET_NAME` | bucket-level actions apply to the bucket itself |
| `ObjectActionsOnUploadPrefix` | `arn:aws:s3:::BUCKET_NAME/uploads/*` | object-level actions apply only inside the `uploads/` prefix |
| `AllowTlsOnly` (bucket) | `arn:aws:s3:::BUCKET_NAME` | the TLS deny must cover the bucket |
| `AllowTlsOnly` (objects) | `arn:aws:s3:::BUCKET_NAME/*` | and every object under it |

* **Bucket ARN** = `arn:aws:s3:::BUCKET_NAME` — no trailing slash, no `/*`. It names the container.
* **Object ARN** = `arn:aws:s3:::BUCKET_NAME/*` — everything inside it. This project narrows its object
  grants to `.../uploads/*` so the role cannot touch keys outside the application prefix.

The same string must appear in three places, and they must match character for character:

1. the bucket you created with `aws s3api create-bucket`,
2. `S3_BUCKET` in `.env` (it is what the application reads),
3. the rendered IAM policy.

Render the policy without editing the template, so the template stays reusable:

```bash
./iam/render-policy.sh cloudshare-it332-example     # writes iam/ec2-s3-least-privilege.rendered.json

aws iam put-role-policy --role-name CloudShareEC2S3Role \
  --policy-name CloudShareLeastPrivilege \
  --policy-document file://iam/ec2-s3-least-privilege.rendered.json
```

The renderer refuses an invalid bucket name, refuses the placeholder itself, aborts if the template no
longer contains exactly four placeholders, and validates the output as JSON before writing it. To do the
same by hand, copy the file and substitute — never assume the placeholder is already gone:

```bash
grep -c BUCKET_NAME_PLACEHOLDER iam/ec2-s3-least-privilege.json   # must print 4 before rendering
grep -c BUCKET_NAME_PLACEHOLDER iam/ec2-s3-least-privilege.rendered.json  # must print 0 after
```

What each concept means:

* **IAM** is AWS's authorization service: JSON policies decide who may call which API on which resource.
* **An IAM Role** is an identity assumed temporarily by a trusted principal (here, EC2).
* **Temporary credentials** are delivered over the instance metadata service and rotate automatically.
* **boto3** walks its default provider chain: environment variables → shared config → **instance
  profile metadata**. On EC2 the last step succeeds, so no key is required in code.
* **Roles beat keys** because a leaked key is valid until rotated, whereas role credentials expire in
  hours and can be revoked by changing the policy.

Verify on the instance:

```bash
aws sts get-caller-identity     # ARN contains :assumed-role/CloudShareEC2S3Role/...
grep -rn "AKIA" . || echo "no access keys in source"
```

## 14. EC2 deployment

1. Launch Ubuntu 22.04, `t3.micro`, attach `CloudShareEC2Profile`.
2. Security Group inbound: `22` from your IP only, `80` from anywhere (Nginx), `8000–8001` from your IP.
   Never open `5000`; it is the container-internal port.
3. Install Docker:

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker
```

4. Deploy (see `docs/DEPLOYMENT.md` for the full runbook):

```bash
git clone <repository-url> cloudshare && cd cloudshare
cp .env.example .env && nano .env
./scripts/start.sh
curl http://localhost:8000/readyz
```

## 15. Flask API documentation

| Method | Path | Purpose | Success |
|--------|------|---------|---------|
| POST | `/upload` | multipart `file` field; validate → S3 put → `head_object` verify | **200** |
| GET | `/node/status` | this node's role, term, heartbeat age, peers | 200 |
| GET | `/cluster/status` | observer view: leader, term, nodes, message log | 200 |
| GET | `/leader` | current coordinator and whether it is local | 200 |
| POST | `/election/start` | manual Bully election | 200 |
| POST | `/internal/heartbeat` | leader → follower liveness frame | 200 |
| POST | `/internal/election` | ELECTION frame from a lower node | 200 `{type: OK}` |
| POST | `/internal/ok` | acknowledgement frame | 200 |
| POST | `/internal/coordinator` | COORDINATOR announcement | 200 `{accepted}` |
| GET | `/healthz` | liveness (Docker health check) | 200 |
| GET | `/readyz` | readiness including an S3 `head_bucket` | 200 / 503 |

`/upload` also returns `verified_in_s3`, `etag`, `size_bytes`, `bucket`, `object_key`, `elapsed_ms`,
`download_url` and `download_url_available`. All responses carry `X-Served-By` and `X-Node-Priority`.

The upload is complete once the object is verified in S3. If the presigned link cannot be generated
afterwards, the response is still **200** with `download_url_available: false` and a `warning`, because the
file genuinely is stored — reporting 503 there would wrongly tell the operator to upload again. Storage
failures return **503** with a classified `reason` (`connectivity`, `no_credentials`, `bucket_missing`,
`access_denied`) and no bucket, ARN or credential detail.

Success is **200, not 201**, because requirement 6 of the brief names `200` and `400` as the correct codes
it grades. The body still carries `"status": "uploaded"`, so the result is machine-readable.

### 15a. Console and inspection endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | dashboard (real statistics, recent files, node list) |
| GET | `/upload` | drag-and-drop upload page with preview and progress |
| GET | `/files` | live bucket listing page |
| GET | `/cluster` | distributed-systems page (coordinator, nodes, frames) |
| GET | `/monitor` | system monitoring page (live probes, heartbeat ages) |
| GET | `/docs` | in-app documentation |
| GET | `/settings` | effective configuration and self-check |
| GET | `/api/dashboard` | statistics for the dashboard (S3 inventory + process counters) |
| GET | `/api/state` | aggregated cluster + storage + recent-upload view |
| GET | `/api/monitor` | node health, heartbeat ages and the coordination log |
| GET | `/api/objects` | live bucket listing under `S3_PREFIX`, newest first, with presigned links |

Dashboard numbers are never seeded. Files, bytes and the type breakdown come from
`list_objects_v2` on the bucket; successful/failed upload counts come from a locked
per-process counter (`app/services/upload_metrics.py`). A bucket that cannot be read
renders as "unavailable", not as zero.

### Upload contract

| Condition | Status | `code` |
|-----------|--------|--------|
| stored and verified by `head_object` | **200** | — |
| filename empty/unsafe | 400 | `invalid_name` |
| extension outside the allowlist | 400 | `unsupported_type` |
| zero bytes | 400 | `empty_file` |
| above `MAX_UPLOAD_MB` | 400 | `too_large` |
| bytes do not match the extension (renamed file) | 400 | `content_mismatch` |
| PDF with no `%%EOF` | 400 | `corrupted_file` |
| S3 unreachable / not permitted | 503 | `reason` field |

The browser's MIME type is never trusted: the payload is classified from its own
signature (`%PDF-`, PNG magic, JPEG SOI, `RIFF….WEBP`, ZIP header). Arabic filenames
are accepted — `تقرير.pdf` becomes `file.pdf` as the object key, with the original
name preserved in `display_name`.

Example:

```bash
curl -i -F "file=@report.pdf" http://localhost:8000/upload
```

```json
{
  "status": "uploaded",
  "node": "node1",
  "bucket": "cloudshare-it332-example",
  "object_key": "uploads/20261126T101500Z-9f2c1ab3d4-report.pdf",
  "size_bytes": 481223,
  "etag": "6f1f0c2a...",
  "verified_in_s3": true,
  "verification": "head_object metadata matched content length",
  "download_url": "https://cloudshare-it332-example.s3.amazonaws.com/...",
  "download_url_available": true
}
```

## 16. Bully algorithm explanation

1. A node that detects a dead coordinator (or receives `POST /election/start`) sends **ELECTION** with its
   priority to every higher-priority peer.
2. A higher peer replies **OK** and starts its own election, so the contest escalates upward.
3. A node that receives OK does **not** claim leadership; it waits for a **COORDINATOR** announcement.
4. The highest live node that receives no OK announces **COORDINATOR** to everyone and becomes leader.
5. Every node records the new `leader_id` and increments `term`; older-term announcements are rejected.

`node2` has priority 20 and `node1` priority 10 (declared in `PEER_PRIORITIES` / `NODE_PRIORITY`), so
`node2` is the initial coordinator. When it dies, `node1` receives no OK from anyone and announces itself.

Two tie-break rules make the algorithm safe under restart:

* A live leader receiving a stale ELECTION re-asserts its own term instead of yielding, so a restarting
  node cannot steal leadership just by booting.
* If two COORDINATOR announcements claim the same term, the higher `(priority, node_id)` pair wins, and
  every node keeps the winner's `leader_priority` so later comparisons use a real number.

## 17. Heartbeat mechanism

* Interval: `HEARTBEAT_INTERVAL_SECONDS=2`. The leader POSTs `/internal/heartbeat` to every peer and
  refreshes its own clock.
* Timeout: `FAILURE_TIMEOUT_SECONDS=6` — three missed beats, which absorbs normal jitter.
* On timeout the follower logs `HEARTBEAT_TIMEOUT` and calls `run_election("heartbeat-timeout")`.
* A 6 s debounce prevents an election storm while one is in flight.

**Heartbeat detection ≠ guaranteed failure detection.** A 6 s gap can mean a crashed container, a paused
process, or a saturated network. The system reacts the same way in all three cases, so the correct claim
is *suspicion with automatic recovery*, not *certainty*.

## 18. Fault tolerance demonstration

```bash
docker stop cloudshare-node2                 # kill the leader
watch -n1 curl -s http://localhost:8000/leader
docker start cloudshare-node2                # it rejoins as follower
```

Expected: within ~6–8 s `node1` reports `leader_id: node1` with a higher `term`; `node2` returns and
adopts the current coordinator. Or run `./scripts/test_cluster.sh` for the scripted version.

## 19. Multithreading implementation

* Gunicorn `--workers 1 --threads ${WEB_THREADS:-16}` gives 16 concurrent request slots per node, in a
  single process. The thread count is the only knob; **never** raise the worker count (see §10).
* A slow S3 `put` blocks on the socket and releases the GIL, so other threads keep serving uploads while
  one request waits on the network — this is why threads, not processes, are the right unit here.
* `NodeService` guards every read/write of membership, term and election state with a `threading.RLock`.
* The upload counter has its own lock, so concurrent increments cannot lose updates.
* Request-scoped state never leaks between threads: the node identity comes from `Config`, not from a
  global "current node" variable.
* `tests/test_concurrency.py` drives 8 threads through real Flask test clients (one client per thread,
  because `test_client` is not thread-safe) and asserts that N uploads produce N distinct object keys,
  one failure does not abort the batch, and the counter equals the number of successes.

## 20. Testing instructions

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                                 # 126 unit + endpoint tests, S3 stubbed
python scripts/verify_cluster.py          # real two-process cluster, no Docker needed
python scripts/verify_storage.py          # real S3-API upload/verify/list, no AWS account
./scripts/test_cluster.sh ./README.md     # live two-container walkthrough (needs Docker)
```

`scripts/verify_cluster.py` is the important one for the failover claim: it launches **two real OS
processes** on ports 8101/8102, seeds `PEER_PRIORITIES`, kills the leader with `SIGKILL`, and polls the
survivor until it reports itself as coordinator. It asserts nine properties, including that the peer
priority is actually visible to the local node — the exact check that catches a dead Bully comparison.
It needs no AWS account and no Docker daemon, so it can be re-run during the oral examination.

For the S3-verified path on a real instance:

```bash
aws s3api head-object --bucket cloudshare-it332-example --key <object_key>
```

Acceptance matrix:

Every row is labelled with what was actually run in this workspace. `PASS` means an executed command
produced the expected output here; `NOT VERIFIED` means the code and instructions exist but the
environment could not execute them, so the claim is deliberately withheld.

| Feature | Evidence | Result |
|---------|----------|--------|
| Unit + endpoint suite | `pytest -q` → 126 passed | **PASS** |
| Flask app boots and routes register | test client hits every endpoint | **PASS** |
| `/upload` valid file | 200 + `verified_in_s3: true` (S3 stubbed) | **PASS** |
| **PDF upload from the browser/API** | 200 + `content_type: application/pdf`; root cause fixed (see CHANGELOG) | **PASS** |
| Arabic filename (`ملف.pdf`) | 200, key keeps `.pdf`, `display_name` preserved | **PASS** |
| Uppercase extension (`REPORT.PDF`) | 200, normalised to `.pdf` | **PASS** |
| PNG / JPG / JPEG | 200 with matching `Content-Type` | **PASS** |
| Renamed non-PDF (`invoice.pdf` = executable) | 400 `content_mismatch`, never stored | **PASS** |
| Truncated PDF (no `%%EOF`) | 400 `corrupted_file` | **PASS** |
| Every navigation page renders | `/upload` `/files` `/cluster` `/monitor` `/docs` `/settings` all 200 | **PASS** |
| Dashboard statistics are real | S3 inventory + process counters, no seeded values | **PASS** |
| Validation matrix | 400 (+`code`) / 500 / 503 asserted per case | **PASS** |
| Presign failure after a stored object | 200 + `download_url_available: false` | **PASS** |
| Classified storage errors, no internals leaked | `reason` codes, no ARN/bucket in body | **PASS** |
| Production config refuses weak token | `create_app` raises `RuntimeError` | **PASS** |
| No credentials in shipping source | scan of `app/`, `scripts/`, `wsgi.py` | **PASS** |
| Path-traversal + filename sanitisation | traversal names rejected/stripped | **PASS** |
| Threaded concurrency | 8 threads → 8 unique keys, counter matches | **PASS** |
| Bully election logic | `pytest tests/test_election.py` (16 tests) | **PASS** |
| Heartbeat + timeout recovery | `pytest tests/test_heartbeat.py` (11 tests) | **PASS** |
| Two-process cluster convergence | `scripts/verify_cluster.py` → 9/9 | **PASS** |
| Automatic takeover after `SIGKILL` | survivor leads in ~2.8 s (3 s timeout) | **PASS** |
| Restarted node rejoins as follower | lower-term restarted node accepts leader | **PASS** |
| Console contract (page, state, listing, registry, escaping) | `pytest tests/test_console.py` (14 tests) | **PASS** |
| Real S3-API upload → `head_object` → list → presigned read | `scripts/verify_storage.py` → 15/15 | **PASS** |
| Both nodes see one object namespace | node2 lists node1's key; identical key sets | **PASS** |
| Rejected file never reaches storage | 400 (type) + 400 (empty), bucket still holds only the valid object | **PASS** |
| Real S3 object existence | `aws s3api head-object` on your bucket | **NOT VERIFIED** (no AWS account) |
| IAM role / no static keys | `aws sts get-caller-identity` → assumed-role | **NOT VERIFIED** (code-side check only) |
| IMDSv2 from inside a container | `http_put_response_hop_limit=2` + `/readyz` | **NOT VERIFIED** (no EC2) |
| `docker build` / `compose config` | `docker compose config` then `build` | **NOT VERIFIED** (no Docker here) |
| Two containers + port mapping | `docker compose ps`, `curl :8000` | **NOT VERIFIED** (no Docker here) |
| EC2 Ubuntu deployment | `docs/DEPLOYMENT.md` runbook | **NOT VERIFIED** (no instance) |
| Nginx load balancing | `--profile bonus`, repeat `X-Served-By` | **NOT VERIFIED** (no Docker here) |

The credential scans *do* pass here: no access-key material exists in the shipping source, and the suite
fails if one is ever added.

## 21. Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `InvalidBucketName` / 403 on S3 | wrong bucket or role not attached | `aws sts get-caller-identity`, check `S3_BUCKET` |
| Both nodes claim leadership | partitioned bridge or missing `PEERS` | verify `docker network inspect cloudshare-net` |
| Higher node never wins | missing `PEER_PRIORITIES` entry, or key mismatch with `PEERS` | `curl :8000/node/status` → every peer must show a non-null `priority` |
| Election loops forever | priorities equal | give distinct `NODE_PRIORITY` values |
| Election stuck in `waiting` | winner died mid-contest | `ELECTION_TIMEOUT_SECONDS` re-runs the contest automatically; check logs for `election-timeout` |
| `400 code=too_large` on a legal file | `MAX_UPLOAD_MB` too low | raise it and restart |
| 403 on `/internal/*` | wrong `INTERNAL_TOKEN` or public source IP | align the token in `.env` |
| Container unhealthy | S3 unreachable or slow start | `docker logs cloudshare-node1`, `curl /readyz` |

## 22. Security considerations

Least-privilege IAM scoped to one bucket prefix; no static credentials anywhere; Block Public Access
enabled; SSE-AES256 on every object; presigned URLs with short TTL; internal endpoints behind a shared
token plus a private-source check; non-root container user; filename sanitisation against traversal;
size and extension allowlists; secrets supplied through environment variables, never committed.

## 23. Limitations

* Both containers share one EC2 host — **host failure loses the whole cluster**.
* Two nodes provide no quorum, so a partition can produce split-brain.
* Heartbeat timeouts cannot distinguish crash from slowness.
* Membership is static (`PEERS`), not discovered dynamically.
* Uploads are synchronous; very large files should use multipart upload or background jobs.
* SQLite-style single-host thinking does not apply: object storage is the only shared state.

## 24. Optional Nginx load balancing

```bash
docker compose --profile bonus up -d
for i in 1 2 3 4; do curl -s -o /dev/null -D - http://localhost/healthz | grep -i x-served-by; done
```

You should see both `node1` and `node2`. Nginx uses `least_conn`, `max_fails=3`, and re-adds the
`X-Served-By` header. **Load balancing ≠ leader election**: the balancer spreads independent requests,
while the election chooses one coordinator for coordination duties. They are independent layers, and the
mandatory project works without Nginx.

## 25. Three-student task distribution

| Student | Responsibility | Deliverables |
|---------|----------------|--------------|
| 1 — Backend & storage | Flask, `/upload`, boto3, validation, threads | `app/routes/upload.py`, `app/services/s3_service.py`, `app/utils/validators.py`, upload tests |
| 2 — AWS & DevOps | S3, IAM, EC2, Docker, networking | `Dockerfile`, `docker-compose.yml`, `iam/`, deployment runbook |
| 3 — Distributed systems | Bully, heartbeats, failover, console | `app/services/election_service.py`, `heartbeat_service.py`, `node_service.py`, election tests |

Every student must be able to explain the full request path: browser → container → S3 → verification.

## 26. AWS cleanup instructions

**Use `scripts/cleanup.sh`. Do not run the manual commands from memory.** The script is the only supported
teardown path because it validates the resource identity before touching anything and asks for a typed
confirmation at every destructive step.

### 26.1 Variables the script reads

The script reads exactly these environment variables — the same names the application uses, so there is no
second naming convention to learn:

| Variable | Required | Default | Meaning |
|----------|----------|---------|---------|
| `AWS_REGION` | no | `us-east-1` | region of the bucket and instance; must match both |
| `S3_BUCKET` | yes, to delete the bucket | empty → bucket step is skipped | the **same** name as in `.env` and the rendered IAM policy |
| `EC2_INSTANCE_ID` | yes, to terminate | empty → instance step is skipped | must be `i-` followed by hex, and must carry the `cloudshare` Name tag |
| `STACK_TAG` | no | `cloudshare` | substring the instance `Name` tag must contain |

There is no implicit default bucket name. A missing `S3_BUCKET` skips bucket deletion rather than guessing,
and a missing `EC2_INSTANCE_ID` skips termination — silent defaults are exactly how the wrong resource gets
destroyed.

### 26.2 Configure the variables safely

Export them in the shell that runs the script, resolved from your own configuration rather than retyped by
hand:

```bash
export AWS_REGION=us-east-1
export S3_BUCKET="$S3_BUCKET"            # already set from .env for the deployment
export EC2_INSTANCE_ID="$EC2_INSTANCE_ID" # from: aws ec2 describe-instances --filters Name=tag:Name,Values=cloudshare
```

Before running anything destructive, check what the script would act on:

```bash
echo "region=$AWS_REGION bucket=$S3_BUCKET instance=$EC2_INSTANCE_ID"
aws sts get-caller-identity                     # correct account?
aws s3api head-bucket --bucket "$S3_BUCKET"     # this bucket exists and is the right one?
aws ec2 describe-instances --region "$AWS_REGION" --instance-ids "$EC2_INSTANCE_ID" \
  --query 'Reservations[].Instances[].{State:State.Name,Name:Tags[?Key==`Name`].Value|[0]}'
```

### 26.3 Run it

```bash
chmod +x scripts/cleanup.sh
./scripts/cleanup.sh
```

The script then, in order: verifies the AWS identity, rejects a malformed instance id, requires the
instance `Name` tag to contain `cloudshare`, makes you **retype the bucket name**, empties the bucket,
purges object versions and delete markers if versioning is on, deletes the bucket, terminates the instance,
and finally lists any remaining running instances.

### 26.4 This is destructive — run it only after the demonstration

Cleanup deletes every uploaded object and terminates the server. The project cannot be demonstrated after
it runs, and S3 object deletion is unrecoverable. Run it only once the live demo and the oral questions are
finished, and only after the deliverables (source, Dockerfile, README, this report) have been archived
locally.

**Verify the instance id and the bucket name before confirming.** The script already requires a matching
`Name` tag and a retyped bucket name; if either check fails it aborts instead of continuing.

### 26.5 Why bucket deletion can fail

`aws s3 rb` refuses a non-empty bucket. Emptying is therefore a real guard rail, not a formality. If the
bucket has **versioning enabled**, `aws s3 rm --recursive` only adds delete markers — the old versions still
occupy space and the bucket still cannot be deleted. The script handles this by listing and deleting all
versions and delete markers with `list-object-versions` + `delete-objects` before removing the bucket. If
you are cleaning up by hand, that version purge is the step people forget.

### 26.6 If you must do it manually

Only when the script cannot run, and only with the same variables. Replace every placeholder with your real
values — never paste a literal bucket name from this document:

```bash
: "${AWS_REGION:?set AWS_REGION}" "${S3_BUCKET:?set S3_BUCKET}" "${EC2_INSTANCE_ID:?set EC2_INSTANCE_ID}"

docker compose --profile bonus down
docker image prune -f

aws s3 rm "s3://$S3_BUCKET" --recursive --region "$AWS_REGION"
aws s3 rb "s3://$S3_BUCKET" --region "$AWS_REGION"

aws ec2 terminate-instances --region "$AWS_REGION" --instance-ids "$EC2_INSTANCE_ID"
aws ec2 describe-instances --region "$AWS_REGION" \
  --filters Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text
```

The `: "${VAR:?}"` lines make the manual sequence abort instead of silently operating on an empty name.
Check the Billing console afterwards for leftover EBS volumes, Elastic IPs or snapshots, which are billed
separately from the instance.

---

### Directory map

```
cloudshare/
├── app/
│   ├── __init__.py            app factory, response headers, error handlers
│   ├── config.py              env-only configuration (no credentials)
│   ├── routes/                upload.py · cluster.py · health.py
│   ├── services/              s3_service · election_service · heartbeat_service · node_service
│   └── utils/                 validators.py · security.py
├── tests/                     upload · validation · election · heartbeat · concurrency
├── nginx/nginx.conf           optional least_conn balancer
├── iam/ec2-s3-least-privilege.json
├── scripts/                   start · stop · test_cluster · cleanup
├── docs/                      AUDIT_REPORT.md · COMPLIANCE.md · API.md · DEPLOYMENT.md · DEMO.md · ORAL_EXAM.md
├── Dockerfile · docker-compose.yml · requirements.txt
└── .env.example · .dockerignore · .gitignore
```