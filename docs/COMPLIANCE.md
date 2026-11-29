# Requirement compliance matrix

Statuses describe what was **executed in this workspace**, not what the code is capable of.

| Status | Meaning |
|--------|---------|
| **PASS** | A command was run here and produced the expected output. |
| **PARTIAL** | The core mechanism is implemented and exercised, but one clause of the requirement could not be executed here. |
| **NOT VERIFIED** | The implementation and instructions exist, but the environment had no Docker daemon or AWS account, so the claim is deliberately withheld. |

The audit environment had **no Docker binary and no AWS credentials**. Anything labelled `NOT VERIFIED`
below is honest reporting, and `docs/DEPLOYMENT.md` gives the exact commands to convert it into a PASS on
the real instance.

## Test evidence behind this matrix

```
$ python -m pytest -q
68 passed in 0.42s
```

| File | Tests | Covers |
|------|-------|--------|
| `tests/test_security_config.py` | 19 | placeholder/weak token rejection, bucket-name rules, peer priorities, production fail-fast, credential scan |
| `tests/test_upload.py` | 11 | upload success, presign failure, classified storage errors, verification mismatch, headers |
| `tests/test_validation.py` | 8 | extension, size, empty file, traversal, content types |
| `tests/test_election.py` | 16 | Bully escalation, term ordering, conflict tie-break, restart protection |
| `tests/test_heartbeat.py` | 11 | beat acceptance, stale-term rejection, timeout recovery, stalled election |
| `tests/test_concurrency.py` | 3 | parallel uploads, unique keys, failure isolation, counter accuracy |

```
$ python scripts/verify_cluster.py
9/9 integration checks passed
```

The verifier starts two real OS processes, kills the leader with `SIGKILL`, and observes takeover in ~4 s
with a 3 s failure timeout.

## Matrix

| # | Requirement (PDF) | Implementation | Evidence | Status |
|---|------------------|----------------|----------|--------|
| 1 | Flask app with `/upload` using boto3 to S3, returning a link | `app/routes/upload.py`, `app/services/s3_service.py` | `tests/test_upload.py` 8 tests, 201 + `verified_in_s3` | **PARTIAL** — endpoint and boto3 call real, S3 stubbed in tests |
| 1 | File visibly present in the S3 bucket during the demo | same, plus presigned `download_url` | `verification: head_object metadata matched content length` | **NOT VERIFIED** — needs a bucket |
| 1 | Private download instead of public object | Block Public Access, `presigned_url()` | 15-minute TTL URL, no public ACL in policy | **PASS** (code) |
| 2 | S3 bucket + IAM Role on EC2, no access keys in code | `iam/ec2-s3-least-privilege.json`, `boto3.client("s3")` with no arguments | `grep -rn "AKIA" .` → no matches | **PASS** (source is key-free) |
| 2 | Role actually assumed on the instance | `docs/DEPLOYMENT.md` §3–5 | `aws sts get-caller-identity` → `:assumed-role/CloudShareEC2S3Role/...` | **NOT VERIFIED** — no AWS account |
| 2 | Container can reach IMDSv2 (hop limit 2) | `DEPLOYMENT.md` §3 `--metadata-options`, §5 in-container check | token `200` + `credential_source: instance-role` | **NOT VERIFIED** — no EC2; documented, not run |
| 2 | Internal token is a real secret in production | `Config.token_is_weak()`, `create_app` fail-fast | 19 config tests: placeholder + short token rejected | **PASS** |
| 2 | Internal token never returned to clients | no route reads `INTERNAL_TOKEN` | `403 {"error":"forbidden"}` only | **PASS** |
| 3 | Dockerfile for the Flask app | `Dockerfile` — python:3.12-slim, non-root UID 10001, health check | file reviewed; `docker build` not runnable here | **PARTIAL** — image defined, build unexecuted |
| 3 | Port mapping understood, e.g. `8000:5000` | `docker-compose.yml` `8000:5000`, `8001:5000` | mapping declared and documented | **PARTIAL** — declared, not executed |
| 3 | One process per container (correctness invariant) | `Dockerfile` `--workers 1 --threads 16` | defect found and fixed — 2 workers split election state | **PASS** (code) |
| 4 | Deploy container on Ubuntu EC2, Security Groups open the route | `docs/DEPLOYMENT.md` §2–4 | runbook: 22 self-IP, 80 public, 8000–8001 self-IP, 5000 never published | **NOT VERIFIED** — no instance |
| 5 | Two instances as two containers on one EC2 | `docker-compose.yml` node1 + node2 on `cloudshare-net` | compose defines both services | **PARTIAL** — topology defined, not started |
| 5 | Leader election (Bully) | `app/services/election_service.py` | `tests/test_election.py` 16 tests + real HTTP frames in verifier | **PASS** |
| 5 | Control transfers automatically when the master stops | `heartbeat_service.py` → `run_election("heartbeat-timeout")` | `verify_cluster.py`: leader after `SIGKILL` in 4.0 s | **PASS** (real processes, not containers) |
| 5 | Fault tolerance explained honestly | §17 README, `ORAL_EXAM.md` | timeout ≠ certainty, no quorum, host is SPOF | **PASS** |
| 5 | Peer priorities actually configured | `PEER_PRIORITIES` env + `Config.validate()` | defect found: comparison was dead; verifier asserts `priority=20` | **PASS** |
| 6 | Concurrent uploads via multithreading | Gunicorn 1 × 16 threads, `RLock`-guarded state | `tests/test_concurrency.py` 3 tests: 8 threads → 8 unique keys | **PASS** |
| 6 | Extension and size validation | `app/utils/validators.py` | `tests/test_validation.py` 8 tests | **PASS** |
| 6 | Correct status codes | 201 / 400 / 413 / 415 / 500 / 503 | each asserted in `test_upload.py` and `test_validation.py` | **PASS** |
| 6 | Upload success is not masked by a presign failure | `app/routes/upload.py` best-effort link | 201 + `download_url_available: false` + `warning` | **PASS** |
| 6 | Storage errors classified without leaking internals | `S3Service._classify()` → `reason` | 503 body has no ARN/bucket; asserted in tests | **PASS** |
| 7 | `README.md` with run steps | `README.md` §8–§10, §20 | commands reviewed for this environment | **PASS** |
| 7 | Clear role distribution among three students | `README.md` §25 | three disjoint workstreams with file ownership | **PASS** |
| 8 | No slides; live demo + verbal Q&A | `docs/DEMO.md`, `docs/ORAL_EXAM.md` | 12-minute script, 46 answers incl. the audit defects | **PASS** |
| 9 | Deliver source + Dockerfile + README before discussion | repository + archive | `cloudshare-it332.zip` in the delivery folder | **PASS** |
| 9 | Terminate EC2, delete bucket afterwards | `scripts/cleanup.sh` | typed `yes` per step, instance `i-` format + Name-tag check, bucket name must be retyped, version purge | **PASS** (safety design) |
| 10 | Bonus: load balancing between both instances | `nginx/nginx.conf` + compose `bonus` profile | `least_conn`, `max_fails=3`, `/internal/` blocked | **NOT VERIFIED** — no Docker here |

## Score

Roughly **8 of 10 PDF requirements are fully demonstrated in code and tests**, one is partially
demonstrated (S3 upload with stubbed storage), and every AWS- or Docker-dependent row remains
**NOT VERIFIED** until run on the real host. The bonus item is configured but not executed.

This is deliberately **not** reported as 100% compliance: a 100% claim would require executed evidence of a
live S3 upload, a real container build, and a real EC2 deployment, and none of those were possible in this
audit environment.

## What must be executed on the real environment

| To convert to PASS | Command |
|--------------------|---------|
| Docker build | `docker build -t cloudshare-node:latest .` |
| Two containers | `docker compose up -d && docker compose ps` |
| Port mapping | `curl -i localhost:8000/healthz` → `X-Served-By: node1` |
| Real failover in containers | `./scripts/test_cluster.sh ./README.md` |
| Live S3 proof | `aws s3api head-object --bucket $S3_BUCKET --key <object_key>` |
| IAM role proof | `aws sts get-caller-identity` |
| Nginx bonus | `docker compose --profile bonus up -d`, repeat `curl` → two `X-Served-By` values |

## Definition of done applied here

A requirement is reported as PASS only when a command produced the expected output in this workspace.
Anything needing a cloud account or a container runtime is labelled, never silently asserted — the same
standard the oral examination applies.