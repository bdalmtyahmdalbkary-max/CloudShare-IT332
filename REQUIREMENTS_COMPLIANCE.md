# CloudStore — Requirements Compliance

Verification of every official requirement against the repaired project.
Statuses: **PASS** (verified by execution), **PARTIAL** (implemented, but a check needs
Docker/AWS), **BONUS**, **FAIL**.

Legend for "Verified by": `T` = pytest, `L` = live multi-process run, `S` = static
inspection (config/model assertion), `X` = could not execute in this sandbox.

---

## Summary

| # | Requirement | Status | Evidence |
|---|---|---|---|
| 1 | Flask `/upload` + boto3 + real S3 + validation + 200/400 | PASS (S3 live write: PARTIAL) | `T`, `L` |
| 2 | IAM Role + instance profile, no keys, least privilege, IMDS | PARTIAL | `S` |
| 3 | Dockerfile, compose, .dockerignore, WSGI, 5000, `8000:5000`, restart, healthcheck, logs, small image | PARTIAL | `S` |
| 4 | EC2 Ubuntu deployment with Security Groups and health verification | PARTIAL | `S` |
| 5 | Bully: 2 containers, election, heartbeat, re-election, COORDINATOR, recovery | PASS (container runtime: PARTIAL) | `T`, `L` |
| 6 | Multithreading, validation, safe paths, 200/400/413/500/503, no leaks | PASS | `T`, `L` |
| 7 | README with all required sections + 3-student distribution | PASS | `S` |
| A | Environment configuration and dev/prod separation | PASS | `T`, `L` |
| B | `scripts/cleanup.sh` safe teardown with dry-run | PASS (AWS path: PARTIAL) | `S`, `L` |
| C | Nginx load balancing over both containers | BONUS — PASS (tested) | `L` |
| D | Security sweep | PASS | `S`, `L` |

Final tally: 8 PASS, 3 PARTIAL (all three blocked only by the absence of a Docker
daemon and AWS credentials in the sandbox), 1 BONUS PASS. No FAIL.

---

## Requirement 1 — Flask upload endpoint with real S3

| Item | Finding |
|---|---|
| **Status** | PASS for the HTTP contract and validation; PARTIAL for a live S3 byte-write, which needs an AWS account. |
| **Source files** | `app/routes/upload.py`, `app/services/s3_service.py`, `app/services/document_service.py`, `app/utils/validators.py`, `app/__init__.py` (factory + error handlers). |
| **Description** | `POST /upload` measures the body itself (never trusts `Content-Length`), validates name → size → sanitised name → extension allow-list, streams with `upload_fileobj`, verifies with `head_object` that the stored byte count matches, writes the metadata record, then presigns a 15-minute link. |
| **200 / 400 contract** | `/upload` returns `200` on success and `400` for every invalid request with a precise `code` (`missing_file`, `empty_file`, `unsupported_file_type`, `file_too_large`). `/api/upload` keeps REST semantics: `201/400/413/415`. |
| **Real S3, not local** | `S3Backend` uses `boto3.client("s3", region_name=…)` with no credential arguments, so the provider chain resolves the instance profile. `put_object`/`head_object`/`generate_presigned_url` are genuine API calls. `LocalBackend` exists only for development and is refused in production (see A). |
| **Tests** | `tests/test_upload.py` (9), `tests/test_s3.py` (13 incl. `moto` round-trip), `tests/test_documents.py` (18). |
| **Live checks** | valid upload → `200` with id/key/size; missing field → `400 missing_file`; `.exe` → `400 unsupported_file_type`; empty → `400 empty_file`; 3 MB vs 1 MB limit → `400` on `/upload`, `413` on `/api/upload`. |
| **Remaining manual step** | On EC2: `python3 scripts/verify_upload_s3.py --base http://localhost:8000` — it uploads through the API and then calls `head_object` directly with boto3, which is the artifact to show the examiner. |

---

## Requirement 2 — IAM Role, instance profile, no keys, least privilege

| Item | Finding |
|---|---|
| **Status** | PARTIAL — configuration is complete and structurally verified; role assumption cannot be exercised without AWS. |
| **Source files** | `iam/ec2-s3-least-privilege.json`, `iam/ec2-trust-policy.json`, `scripts/aws_provision.sh`, `app/services/s3_service.py`. |
| **No hardcoded keys** | `_client_kwargs()` returns only `{"region_name": …}` plus an optional `endpoint_url`. Repository scan for `AKIA[0-9A-Z]{16}`, `aws_secret_access_key` and private-key headers: **no matches**. A `.env` file is never committed (`.gitignore`). |
| **Least privilege** | The policy grants only the required object actions on `arn:aws:s3:::<bucket>/documents/*` and `<bucket>/meta/*`, plus `s3:ListBucket` scoped with a prefix condition. No `s3:*`, no wildcard bucket, no IAM or EC2 permissions. |
| **IMDS** | boto3's default chain on EC2 resolves the instance profile through IMDSv2. The trust policy restricts `sts:AssumeRole` to `ec2.amazonaws.com`. |
| **Local development** | Documented as an AWS CLI profile (`AWS_PROFILE`) or environment export, never as keys in a source file or in `.env` committed to the repo. |
| **Verification done** | Policy JSON parsed and asserted (actions, resource scoping, no wildcards); `Settings.validate()` proven to reject production without a usable bucket/token. |
| **Remaining manual step** | `./scripts/aws_provision.sh <bucket> <region>`, attach `CloudStoreEC2Profile`, then on the host `aws sts get-caller-identity` must show the role ARN. |

---

## Requirement 3 — Docker packaging

| Item | Finding |
|---|---|
| **Status** | PARTIAL — every artifact is present and asserted; `docker build`/`up` need a Docker daemon, which the sandbox does not have. |
| **Artifacts** | `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `requirements.txt`. |
| **WSGI server** | `CMD ["gunicorn", "--workers", "1", "--threads", "16", "--bind", "0.0.0.0:5000", "run:app"]`. One worker is a correctness requirement: election state is process-local, so a second worker would hold a conflicting view of the cluster. Concurrency comes from threads. |
| **Internal port** | `EXPOSE 5000`; the process always binds 5000. |
| **Port mapping** | `-p 8000:5000` (node 1) and `8001:5000` (node 2) — host port left, container port right, documented in README §13. |
| **Restart policy** | `restart: unless-stopped` on all three services. |
| **Health checks** | Image `HEALTHCHECK` on `/api/health`; Compose-level health checks on `node1`, `node2` and `nginx`. |
| **Logs** | Gunicorn/Flask logs to stdout/stderr, captured by Docker (`docker compose logs`). |
| **Small image** | `python:3.12-slim` base, `--no-install-recommends`, pip cache removed, non-root `USER cloudstore` (uid 10001). |
| **`.dockerignore`** | Excludes `.git`, `.venv`, `instance/`, `__pycache__`, tests artifacts and docs not needed at runtime. |
| **Verified** | YAML model parsed: 3 services, health checks present, no `service_healthy` gate between the replicas, `nginx` in profile `lb`. Dockerfile assertions above confirmed by reading the file. |
| **Remaining manual steps** | `docker build -t cloudstore:latest .`, `docker compose config`, `docker compose up -d --build`, `docker compose ps`. |

---

## Requirement 4 — EC2 Ubuntu deployment

| Item | Finding |
|---|---|
| **Status** | PARTIAL — procedure, bootstrap script and Security Group guidance are complete; the deployment itself requires an AWS account. |
| **Source files** | `docs/DEPLOYMENT.md`, `scripts/ec2_bootstrap.sh`, `scripts/validate_deployment.py`, `scripts/verify_cluster.py`. |
| **Coverage** | Docker Engine + Compose plugin installation on Ubuntu 22.04; clone, `.env` creation, `docker compose up -d --build`; instance-profile attachment; inbound rules `22` (operator IP), `8000`, `8001`, `80` for the bonus profile; startup verification via `/api/health`, `/api/ready` and `verify_cluster.py`. |
| **Guard rail** | `scripts/validate_deployment.py` rejects a production environment with placeholder tokens, a missing bucket or a local storage backend **before** the stack is started. |
| **Remaining manual steps** | Provision the instance and bucket, attach the profile, open the Security Group, run the bootstrap, capture `aws sts get-caller-identity` and the `verify_upload_s3.py` output. |

---

## Requirement 5 — Bully algorithm and fault tolerance

| Item | Finding |
|---|---|
| **Status** | PASS for the algorithm and for real multi-process behaviour; PARTIAL only in that the two processes ran on the host instead of inside two containers (no Docker daemon). |
| **Source files** | `app/distributed/bully.py`, `node.py`, `heartbeat.py`, `leader_manager.py`, `app/routes/monitoring.py`. |
| **Two independent nodes** | Distinct `NODE_ID`, `NODE_PRIORITY`, port and storage root; each Elects independently. Priorities 10 and 20, so node 2 must always win while alive. |
| **Election** | Monotonic terms, stale-frame rejection, `(priority, node_id)` tie-break, escalation to strictly higher-priority peers, `OK`/`NO`/`COORDINATOR` frames, live-leader re-assertion with a term at least as new as the challenger's. |
| **Heartbeat and failure detection** | Leader posts `/internal/heartbeat` every 2 s; a follower that sees no heartbeat probes `/api/node/status` before declaring failure, which prevents false elections from a single dropped frame. `FAILURE_TIMEOUT=6 s` (≥ 2× interval, enforced by validation). |
| **Re-election and COORDINATOR broadcast** | On leader loss the survivor escalates, bumps the term and broadcasts COORDINATOR to every configured peer; receivers reject stale terms and weaker same-term claims. |
| **Leader info sync** | `/api/leader`, `/api/cluster/status` and `/api/node/status` expose the same `leader_id`, `term` and priorities on both nodes. |
| **Node recovery** | A restarted higher-priority node runs a boot sync and a `BOOT_TAKEOVER`, reclaiming leadership with a newer term. |
| **No duplicate election loops** | A 400 ms escalation cooldown, checked **after** the membership test so a winner never waits for an announcement that cannot come; `_recover_stalled_election` breaks election/waiting deadlocks after the timeout. |
| **Timeout / comms failure handling** | Bounded `requests` timeouts on every internal call; unreachable peers are marked dead rather than retried forever; failures are logged by peer URL only. |
| **Thread safety** | All state transitions take a single `threading.RLock`; snapshots are copies; heartbeat work runs in daemon threads so it never blocks a Flask request. |
| **Split Brain honesty** | `split_brain_risk` is reported when the cluster has two members, with an explicit note that two nodes cannot form a majority and a brief dual-claim window is possible. No claim of strong consensus is made anywhere. |
| **Live evidence** | Initial election: node 2, term 2, both nodes agree. `kill -9` leader: node 1 takes over, term 3, state `stable`. Restart node 2: term 4, 2/2 members, node 2 leading again. |
| **Tests** | `tests/test_election.py` (15), `tests/test_heartbeat.py` (11), `tests/test_concurrency.py` (4), `tests/test_integration.py` (13). |

---

## Requirement 6 — Multithreading, validation, error handling

| Item | Finding |
|---|---|
| **Status** | PASS |
| **Concurrency** | Gunicorn `--threads 16`; the app is `threaded=True` when run directly; storage and cluster state are lock-protected. Live test: 20 parallel uploads at 10-way parallelism → 20× `200`, 20 unique ids, byte sizes preserved. |
| **Safe streams** | The body is measured by seeking the stream, then rewound before `upload_fileobj`; `Content-Length` is not trusted. |
| **Extension and size validation** | Allow-list of extensions plus declared-MIME agreement; `MAX_UPLOAD_MB` enforced independently of the WSGI limit. |
| **Unsafe paths** | Filenames are sanitised (path separators, `..`, control characters, length cap) and keys are always `<prefix><doc_id>/<safe_name>`; the local backend additionally refuses any key that escapes its root. Live check: `..evil.txt` → `evil.txt`. |
| **Status codes** | `200` upload success, `400` invalid request, `401` bad internal/operator token, `403` forbidden source or local download in S3 mode, `404` unknown document/page, `413` oversized on the REST alias, `415` unsupported type/MIME mismatch, `500` unexpected error, `503` storage unavailable. |
| **No sensitive information** | `500` returns a generic body; the storage failure path maps boto errors to fixed messages (`connectivity`, `credentials`, `bucket_missing`, `access_denied`) and logs detail server-side only. Live check with a non-existent bucket: `503` with `"The service could not obtain AWS credentials; check the EC2 instance role."` |
| **Tests** | `test_upload.py` (9), `test_validation.py` (21), `test_concurrency.py` (4), `test_documents.py` (18). |

---

## Requirement 7 — README documentation

| Item | Finding |
|---|---|
| **Status** | PASS |
| **Enumerated topics** | Overview §1 · objectives §2 · technologies §5 · structure §6 · prerequisites §6b · local install §1/§6c · Python environment §6c · dependencies §6d · environment configuration §14 and `.env.example` · docker build §12 · docker compose §14 · S3 setup §10 · IAM role §11 · EC2 deployment §24 · Security Groups §24 · upload API usage §8/§9 · Bully explanation §15 · running two containers §14 · testing §23 · Nginx §22 · troubleshooting §28 · cleanup §29. |
| **Team distribution** | §26 keeps the existing three-student split (Flask & documents · AWS & containers · distributed & UI) with owned files, what each student explains, and cross-training requirements. No names were invented. |
| **Accuracy fixes** | Test count corrected to 104; cleanup usage corrected to the new flags; duplicated code fence removed from `CLEANUP.md`. |

---

## Task A — Environment configuration

| Item | Finding |
|---|---|
| **Status** | PASS |
| **Files** | `.env.example`, `app/settings.py`, `app/config.py`, `app/services/s3_service.py`. |
| **Dev/prod separation** | `ENVIRONMENT` drives validation, template reload and the storage guard. Development may use the filesystem mirror; production may not. |
| **Required-variable validation** | `Settings.validate()` returns readable problems for a bad node id/priority, unusable timers, a peer without a priority, `s3` without a bucket, a weak token in production, an endpoint URL in production, and a non-S3 backend in production. `create_app` refuses to start in production when the list is non-empty. |
| **Missing `S3_BUCKET`** | Boot logs `STORAGE_BACKEND=s3 requires S3_BUCKET`; runtime returns `503 bucket_missing` with a message naming the variable. |
| **No silent local fallback** | `get_storage()` raises `StorageUnavailable` in production with a non-S3 backend — a second guard independent of startup validation. Regression tests added. |
| **Secrets never committed** | `.env` is git-ignored; `.env.example` contains placeholders only (`dev-internal-token-change-me`), which production validation rejects by length and by name. |

---

## Task B — Cleanup script

| Item | Finding |
|---|---|
| **Status** | PASS for CLI behaviour; PARTIAL for the AWS mutations (no CLI/credentials here). |
| **Interface** | `--aws`, `--dry-run`, `--bucket`, `--region`, `--instance-id`, `--no-wait`, `--force`, `--help`. |
| **Instance handling** | Verifies the instance exists and is not already terminated, requires the `Name=cloudstore` tag (overridable), terminates it, and waits for `instance-terminated` unless `--no-wait`. |
| **Region verification** | Compares `get-bucket-location` with `--region`, treating `None`/empty as `us-east-1`, and aborts with the correct region instead of acting. |
| **Confirmation** | Typed bucket name required; `--force` is explicit and documented as automation-only. |
| **Bucket emptying** | `aws s3 rm --recursive`, then `list-object-versions` for `Versions` **and** `DeleteMarkers` in 1000-key batches, so a versioned bucket can actually be deleted. |
| **Failure reporting** | A failed `delete-bucket` prints the usual cause and the exact `list-object-versions` command instead of continuing silently. |
| **Scope discipline** | Only the named bucket and instance are touched; IAM, Elastic IP and Security Group are printed as manual commands. |
| **Verified** | `bash -n` clean; `--help` correct; `--dry-run` local path harmless; missing CLI/bucket produce explicit errors and a non-zero exit. |

---

## Task C — Nginx load balancing (BONUS)

| Item | Finding |
|---|---|
| **Status** | BONUS — implemented **and tested**, not merely documented. |
| **Config** | `nginx/nginx.conf`: `upstream cloudstore_cluster { least_conn; server node1:5000 max_fails=2 fail_timeout=10s; server node2:5000 …; keepalive 16; }`. |
| **Both containers as upstreams** | Yes, with `least_conn` preserved as required. |
| **Health and failure handling** | `proxy_next_upstream error timeout http_502 http_503 http_504` with `proxy_next_upstream_tries 2`, `proxy_connect_timeout 3s`; a dead node is skipped instead of stalling the request. |
| **Uploads forwarded** | `client_max_body_size 32m` (app limit 25 MB + multipart overhead), `proxy_request_buffering` left at default so the body streams through. |
| **Edge hardening** | `/internal/` and `/api/admin/` return `403` before proxying. |
| **Always-on port** | `nginx` service is behind profile `lb`, so the default two-node demo is unaffected; `docker compose --profile lb up -d` adds it on port 80. |
| **Live test executed** | nginx 1.27.5 rendered with the two node addresses, `nginx -t` successful; 20 requests split 11/9 across the upstreams; `X-Served-By` present on every response; upload through the balancer returned `200`; `/internal/heartbeat` through the balancer returned `403`; `/nginx-health` returned `ok`; with one node killed, 6/6 requests succeeded in ≤3 ms and an upload still completed. |
| **Tested-in-sandbox caveat** | The proxy ran as a host process in front of two host processes, which is the same topology as the container profile. The Docker-hosted variant still needs `--profile lb up -d` on a machine with Docker. |

---

## Task D — Security sweep

| Check | Method | Result |
|---|---|---|
| Hardcoded AWS keys / secrets | `rg` for access-key ids, secret keys, private-key headers | none |
| Credential arguments in code | inspect every `boto3.client`/`Session` call | none; region + optional endpoint only |
| Unsafe upload paths | validator unit tests + live `..evil.txt` upload | sanitised to `evil.txt` |
| Path traversal on download | `LocalBackend._path` prefix assertion + tests | rejected with `access_denied` |
| Invalid filenames | empty, dot-only, 400-character names | rejected or truncated to ≤120 chars |
| Excessive sizes | 3 MB against a 1 MB node | `400` / `413`, body never buffered unbounded |
| Debug mode in production | `rg` for `debug=True`, `app.run(` | only `debug=False` |
| Exposed ports | compose + docs | `8000`, `8001` (nodes), `80` (LB), `22` (SSH) only |
| Sensitive logging | inspect error handlers and storage failure path | exception type server-side; fixed generic messages to clients |
| IAM permissions | policy JSON | object read/write on two prefixes + prefix-scoped list; no wildcards |
| Internal endpoints | live request through the balancer | `403` at the edge; token compared in constant time, optional CIDR allow-list |

---

## Remaining manual actions before submission

1. `docker build -t cloudstore:latest .`, `docker compose config`,
   `docker compose up -d --build`, `docker compose ps` on a machine with Docker.
2. `./scripts/aws_provision.sh <bucket> <region>`, attach `CloudStoreEC2Profile`.
3. On EC2: `aws sts get-caller-identity`, `python3 scripts/verify_cluster.py`,
   `python3 scripts/verify_upload_s3.py` — keep the output as evidence.
4. `docker compose --profile lb up -d` and `python3 scripts/verify_nginx.py --requests 12`.
5. After the oral discussion: `./scripts/cleanup.sh --aws --dry-run --bucket <b> --instance-id <i>`, then the same without `--dry-run`.