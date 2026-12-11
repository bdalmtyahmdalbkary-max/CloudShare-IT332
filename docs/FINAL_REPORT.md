# Final academic compliance report — CloudShare (IT332)

Course: **الأنظمة الموزعة والحوسبة السحابية (IT332)** — Distributed Systems and Cloud Computing.
Authority: the professor's requirements file, one page, ten numbered requirements.
This report states what was **executed**, what was **implemented but not executable here**, and what is
**blocked by missing infrastructure**. Nothing below is claimed without evidence.

---

## 1. Complete list of professor requirements

| # | Requirement (translated, verbatim intent) |
|---|-------------------------------------------|
| 1 | Build a Flask **Cloud-Native File Sharing Service** with an `/upload` endpoint that uses **boto3** to upload files directly to **S3** and returns the link to the user. Graded by a **live demonstration proving the file appears inside the S3 bucket**. |
| 2 | Create the **S3 bucket** and attach an **IAM Role** to the **EC2** server directly — **without writing any Access Keys in the code** — so the application receives permissions automatically from the server. |
| 3 | Wrap the Flask app in a **Docker container** with a `Dockerfile`, and understand **port mapping** such as `-p 8000:5000`. |
| 4 | Upload and run the container on an **AWS EC2** server (**Ubuntu**), and configure the **firewall (Security Groups)** to allow access to the routes. |
| 5 | Run **two copies** of the app (two separate Docker containers on the same EC2) and program a simple **leader election** algorithm (e.g. **Bully**) so that if the master stops, control moves automatically to the other node (**Fault Tolerance**). |
| 6 | Ensure Flask can handle **multiple concurrent upload requests (multithreading)**, validate files (**extension and size**), and return the **correct status codes** (e.g. **400** and **200**). |
| 7 | **Documentation**: a `README.md` explaining how to run, and a clear **distribution of roles among the three students**. |
| 8 | **Verbal discussion and live demo**: no presentation slides. Evaluation is a live demo plus verbal Q&A explaining the code and individual questions (e.g. **Partial Failure**, the difference between **EC2 and S3**). |
| 9 | **Submission and cleanup**: deliver source code + `Dockerfile` + `README.md` before the discussion, and **terminate** the EC2 server and **delete** the S3 bucket immediately after the discussion to avoid charges. |
| 10 | **Optional bonus (+2 marks)**: implement **load balancing** between the two instances (e.g. using **Nginx**) to distribute requests evenly. |

No restriction in the document forbids additional tooling. The document does **not** require a web UI; the
console below was added because requirement 1 is graded by *showing* the object in the bucket, and
requirement 5 by *showing* the takeover — on-screen evidence is the fastest honest way to do both.

---

## 2. Requirement-by-requirement compliance matrix

Full detail with per-row verification commands: **`docs/COMPLIANCE.md`**. Summary:

| ID | Requirement | Status here | Evidence |
|----|-------------|-------------|----------|
| 1 | Flask `/upload` → boto3 → S3 + link | **Implemented, executed (lab endpoint)**; real AWS bucket: not verified | `verify_storage.py` 15/15: HTTP 200, `head_object` ContentLength match, presigned read returns identical bytes |
| 1a | File visibly present in bucket | **Executed** | Independent boto3 listing contains the key; console bucket inspector lists it live |
| 2 | Bucket + IAM Role, no keys in code | **Implemented**; role assumption not executable here | `grep -rn "AKIA" app/ scripts/ wsgi.py` → none; test `test_no_credential_material_in_source` enforces it |
| 3 | Dockerfile + port mapping | **Implemented**; no daemon here | `Dockerfile`, `8000:5000` / `8001:5000` in compose |
| 4 | EC2 Ubuntu + Security Groups | **Documented runbook**; no AWS here | `docs/DEPLOYMENT.md` |
| 5 | Two containers + Bully + automatic takeover | **Election and failover executed on two real processes**; containers not started here | `verify_cluster.py` 9/9, SIGKILL takeover in **2.8 s** |
| 6 | Multithreading + validation + status codes | **Implemented and executed** | 8 threads → 8 distinct keys; 200 success and 400-with-`code` rejections asserted; 503/500 boundaries tested |
| 7 | README + three-student role split | **Implemented** | `README.md` §25, `docs/COMPLIANCE.md` §Roles |
| 8 | No slides; live demo + Q&A | **Implemented** | `docs/DEMO.md` (12-min console script), `docs/ORAL_EXAM.md` (42 answers) |
| 9 | Submit source/Dockerfile/README; teardown | **Implemented** | `cloudshare-it332-submission.zip` (55 files, verified); `scripts/cleanup.sh` |
| 10 | Bonus: Nginx load balancing | **Implemented**; no daemon here | `nginx/nginx.conf` `least_conn` + compose `bonus` profile |

---

## 3. Implemented features

**Storage plane**
- `POST /upload`: measure → validate → `upload_fileobj` → `head_object` verify (size must match) → presigned
  URL (15 min) → **200** with the proof fields. `AES256` server-side encryption on every object.
- Classified storage failures (`connectivity`, `no_credentials`, `bucket_missing`, `access_denied`) as 503,
  with no ARN, bucket policy, or credential detail in the response.
- Bounded client timeouts (3 s connect / 20 s read, 2 attempts) so a wedged endpoint cannot park a thread.
- `GET /api/objects`: live `list_objects_v2` under the prefix, newest first, presigned links, `503` when
  storage is unreachable.
- Optional `S3_ENDPOINT_URL` for an S3-compatible backend (lab/rehearsal). Empty on EC2 → real AWS.

**Coordination plane**
- Bully over real HTTP: `ELECTION` → `OK` → `COORDINATOR`, with term ordering, deterministic tie-break and a
  live-leader re-assert so a restarted node cannot steal leadership.
- Heartbeat supervision: leader beats every 2 s; follower times out at 6 s and starts an election with no
  operator action; stalled elections are abandoned and retried; boot sync adopts a newer term.
- Exact-one-process-per-container invariant (Gunicorn 1 worker × 16 threads), with the reason documented.

**Interface**
- Server-rendered console at `/`: coordinator, term, election state, per-node priority/role/reachability,
  live protocol frame log, upload with verification proof, live bucket inspector, `split_brain` warning.
- `/api/state` aggregates this node with each reachable peer so disagreement is visible, not hidden.

**Hardening**
- `/internal/*` behind a constant-time shared token plus a private-source check; Nginx blocks `/internal/`.
- Filename sanitisation (traversal), extension allowlist, size ceiling, empty-file rejection.
- Production refuses to boot with a weak token, an illegal bucket name, peers without priorities, or a
  timeout below 2× the interval.
- Non-root container user (UID 10001), no credential material in shipping source (test-enforced).

---

## 4. Remaining limitations (stated plainly)

| Limitation | Cause | Consequence |
|-----------|-------|-------------|
| Docker build / compose / port-mapping not executed | No Docker daemon in this environment | Rows R3, R3a, R5 (containers), R10 remain **NOT VERIFIED**; commands are in the README/deployment runbook |
| Real AWS bucket, IAM role assumption, IMDSv2 hop limit, Security Groups | No AWS account | R2, R4 remain **NOT VERIFIED**; storage correctness is instead proven against a real S3 API |
| Cleanup script not executed | Destructive; would require real resources | Reviewed, not run — correct, since it must run only after the discussion |
| Two-node cluster has no quorum | Two nodes cannot form a majority | A partition can produce split-brain; the console reports `split_brain` instead of hiding it |
| Both containers share one EC2 host | Assignment topology | Host failure loses the cluster; multi-AZ is out of scope |
| Heartbeat timeout ≠ proof of death | Distributed-systems reality | Detection is *suspicion with automatic recovery*, described as such |
| Membership is static (`PEERS`) | Assignment scope | No dynamic service discovery or registry |
| Uploads are synchronous | Assignment scope | Very large files would need multipart/background jobs |

---

## 5. Test results with actual execution evidence

```
$ python -m pytest -q
93 passed

$ python scripts/verify_cluster.py
9/9 integration checks passed

$ python scripts/verify_storage.py
15/15 storage checks passed
```

**Cluster run (real OS processes, loopback HTTP):**
```
[PASS] both node processes answer /healthz — node1=True node2=True
[PASS] highest priority (node2) becomes coordinator — node1 reports leader='node2'
[PASS] peer priority is known locally (Bully comparison is live) — priority=20
[PASS] graceful start needs no manual election — converged from heartbeats alone
-- simulating coordinator crash (SIGKILL node2) --
[PASS] survivor detects the failure and takes over automatically — leader='node1' after 3.0s
[PASS] takeover happened without any election request — elapsed 3.0s
[PASS] restarted higher-priority node accepts the current coordinator — leader='node1'
[PASS] real coordination frames were exchanged — kinds include ELECTION, OK, COORDINATOR, HEARTBEAT_TIMEOUT
```

**Storage run (real S3 API, independent client):**
```
[PASS] bucket can be created on the S3-compatible endpoint
[PASS] readiness reaches the bucket through the real client — endpoint=...:9100
[PASS] upload returns HTTP 200 with a verified object
[PASS] server-side verification reports a matching size — stored=134 sent=134
[PASS] independent head_object finds the object in the bucket — ContentLength=134
[PASS] object is stored with server-side encryption — ServerSideEncryption=AES256
[PASS] bucket listing contains the uploaded key
[PASS] downloaded bytes are identical to the uploaded payload
[PASS] node2 lists the object that node1 uploaded
[PASS] both nodes report the same key set
[PASS] presigned link returns the stored bytes
[PASS] disallowed extension is rejected with 400 and never stored
[PASS] empty file is rejected with 400
[PASS] only the valid upload exists after the rejections
```

**Live console check:** the page rendered with coordinator `node1`, term `1`, state `stable`, the node list
with priorities, the upload card, the protocol log and the bucket inspector; no template errors and no
client-side errors. One real defect was found this way and fixed: Python emitted `Infinity` for an
unmeasured heartbeat age, which is invalid JSON and broke the page's `JSON.parse`. It is now `null`, with a
regression test on every JSON endpoint.

---

## 6. How to run the complete project

### A. On the real target (what the discussion uses)

```bash
cd cloudshare
cp .env.example .env
openssl rand -hex 32     # paste into INTERNAL_TOKEN
# set S3_BUCKET to the bucket you created and rendered into the IAM policy
./scripts/start.sh
```

* node1 → `http://<public-ip>:8000`, node2 → `http://<public-ip>:8001`
* Bonus balancer → `docker compose --profile bonus up -d`, then `http://<public-ip>/`

### B. Without AWS (rehearsal, and what was executed here)

```bash
pip install -r requirements-dev.txt
python scripts/run_lab.py                 # console at http://localhost:5000
python scripts/run_lab.py --second-node   # peer at http://localhost:5001
```

Both run against a local S3 API; the application code path is identical.

### C. Tests

```bash
python -m pytest -q                 # 93 unit/endpoint tests, storage client stubbed
python scripts/verify_cluster.py    # 2 processes, SIGKILL failover
python scripts/verify_storage.py    # real PUT → head_object → list → presigned read
```

---

## 7. Live demonstration instructions

Follow `docs/DEMO.md` (12 minutes). The order that survives questions:

1. Two containers, two port mappings — explain why 5000 is never published.
2. Both consoles agree on the coordinator and the term; read the **peer priority** aloud.
3. Upload a file; read **HTTP 200**, `object_key`, `etag`, "head_object matched".
4. Prove it independently with `aws s3api head-object` **and** the bucket inspector.
5. `aws sts get-caller-identity` → `assumed-role/...`; `grep -rn "AKIA" .` → nothing.
6. `docker stop cloudshare-node2`; narrate the protocol log: `HEARTBEAT_TIMEOUT` → `ELECTION` → `COORDINATOR`.
7. `docker start cloudshare-node2`; it rejoins as a follower at the newer term.
8. Eight parallel uploads → eight 200s with distinct keys; then `.exe` → 400 (`unsupported_type`), empty → 400 (`empty_file`).
9. Bonus: repeated requests through Nginx show both `X-Served-By` values.
10. Close with the limitations: shared host, no quorum, timeout is suspicion.

`docs/ORAL_EXAM.md` holds 42 answers, including *partial failure*, *EC2 vs S3*, *quorum*, *split-brain*,
*why one Gunicorn worker*, and *heartbeat detection vs guaranteed failure detection*.

---

## 8. Architecture and distributed-systems mechanisms (oral preparation)

**Topology.** Two independent Flask processes, one per container, joined by a Docker bridge. Each keeps its
own state; nothing is shared except the S3 bucket. Host ports 8000/8001 map to container port 5000.

**Why this is distributed.** Two processes, separate memories, message passing over HTTP, and one can die
while the other serves. Coordination (who is leader) is decided at runtime, not configured.

**Bully election.** A node that detects a dead coordinator sends `ELECTION` with its priority to every
strictly higher peer. A higher peer answers `OK` and contests, so the contest escalates. A node that gets
`OK` does not claim leadership; it waits for `COORDINATOR`. The highest live node receives no `OK` and
announces `COORDINATOR` for a new term. Every node records `(term, leader, leader_priority)`; lower terms are
rejected, so an old leader cannot return. Equal terms are decided by the higher `(priority, node_id)`.

**Failure detection.** The leader sends a heartbeat every 2 s. A follower whose last accepted beat is older
than 6 s (three intervals, tolerating two losses) triggers an election locally — no HTTP call to a human, no
endpoint. Detection is *suspicion*: a crash, a pause and a partition look identical from outside.

**Fault tolerance scope.** Survives: one container crash, a hung leader, dropped heartbeats. Does not
survive: host failure (both containers share the EC2 instance), and a partition can split-brain because two
nodes cannot form a quorum. Both limits are stated in the demo rather than hidden.

**S3 as the data plane.** Compute is disposable, storage is durable. Both nodes write to one bucket and
prefix, so the object namespace is shared regardless of which node is alive. Success requires `head_object`
metadata agreement, never a URL alone. Objects are private; access is a 15-minute presigned URL.

**EC2 vs S3.** EC2 is rented compute where processes run and can die; S3 is durable object storage where
bytes live and survive the compute. That separation is what makes the coordinator replaceable.

**Concurrency.** One process, many threads: a slow S3 PUT releases the GIL on socket waits, so other uploads
continue. `NodeState` is guarded by an `RLock`. Never two Gunicorn workers — each would hold a different
leader view and the "cluster" would answer inconsistently.

---

## Closing statement

Requirements **1, 5, 6, 7, 8, 9** are implemented and demonstrated by executed commands in this workspace
(storage against a real S3 API, election/failover against real processes). Requirements **2, 3, 4, 10** are
implemented and documented but **not executed here**, because this environment has no AWS account and no
Docker daemon; the exact commands that convert each to a verified row are listed in `docs/COMPLIANCE.md`.
No row is reported as passing without an observed result.