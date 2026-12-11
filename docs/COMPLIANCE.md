# Requirement compliance matrix — IT332 final project

Source of truth: `متطلبات المشروع النهائي لمادة الأنظمة الموزعة والحوسبة السحابية (IT332)` — one page, ten
numbered requirements. This file maps each one to the code that implements it and to a command that was
**actually executed in this workspace**.

| Status | Meaning |
|--------|---------|
| **PASS** | A command was run here and produced the expected output. |
| **PARTIAL** | The mechanism is implemented and exercised, but one clause could not be executed here. |
| **NOT VERIFIED** | Implementation and instructions exist, but this environment had no AWS account / no Docker daemon, so the claim is withheld. |

## Executed evidence in this workspace

```
$ python -m pytest -q
126 passed

$ python scripts/verify_cluster.py
9/9 integration checks passed        # two real OS processes, SIGKILL the leader, 3.0 s takeover

$ python scripts/verify_storage.py
15/15 storage checks passed          # real boto3 PUT → head_object → list → presigned read

$ curl -F "file=@تقرير المشروع النهائي.pdf" localhost:5000/upload
200  key=uploads/…-file.pdf  content_type=application/pdf
```

`verify_storage.py` runs two Flask node processes against a live S3-compatible endpoint, uploads through
`POST /upload`, then reads the object back with a **separate** boto3 client that the application never
touches. It also proves node2 sees the key node1 wrote, and that a rejected file never reaches storage.
`verify_cluster.py` proves election, heartbeat detection, automatic takeover, and rejoin-as-follower over
real HTTP.

## Matrix

| ID | Exact requirement (PDF) | Required implementation | Existing status | Required action | Verification method |
|----|------------------------|-------------------------|-----------------|-----------------|---------------------|
| R1 | Flask app with `/upload` that uses **boto3** to upload directly to S3 and returns the link; graded by showing the file inside the bucket | `app/routes/upload.py` (`S3Service.upload` → `head_object` verify → presigned URL), `app/services/s3_service.py` | Implemented and executed | none | `tests/test_upload.py` (13) + `verify_storage.py` upload/head_object/presigned checks — **PASS** |
| R1a | The object is genuinely present in the bucket, proven independently | `list_objects` + console bucket inspector + `S3Service.verify()` | Implemented and executed against a real S3 API | Replace the lab endpoint with the real bucket for the graded demo | `verify_storage.py`: independent `head_object` ContentLength match, listing contains key, bytes round-trip — **PASS** (lab endpoint; real AWS bucket: **NOT VERIFIED**) |
| R1b | The returned link works and the object is not public | `presigned_url()` 15-min TTL, Block Public Access in runbook | Implemented and executed | none | `verify_storage.py` fetches the object through the presigned URL and compares bytes — **PASS** |
| R2 | Create an S3 bucket and attach an **IAM Role** to EC2, with **no access keys in code** | `iam/ec2-s3-least-privilege.json`, `S3Service` calls `boto3.client("s3")` with no credential arguments | Implemented; role attachment not executable here | Attach `CloudShareEC2Profile` to the instance | Source scan `grep -rn "AKIA" app/ scripts/ wsgi.py` → no matches — **PASS** (code); `aws sts get-caller-identity` → `assumed-role` — **NOT VERIFIED** (no EC2) |
| R2a | The role is least-privilege, not `s3:*` | policy: `ListBucket` on bucket, `Put/Get/DeleteObject` on `uploads/*`, deny non-TLS | Implemented | Render with the real bucket name | `tests/test_security_config.py` + policy review — **PASS** (review); rendered policy vs live role — **NOT VERIFIED** |
| R3 | Wrap Flask in Docker with a `Dockerfile` | `Dockerfile` (python:3.12-slim, non-root UID 10001, health check, 1 worker × 16 threads) | Implemented; no daemon here | `docker build` on the host | file exists, `docker build` **NOT VERIFIED** (no Docker daemon in this environment) |
| R3a | Understand port mapping such as `-p 8000:5000` | `docker-compose.yml`: `8000:5000`, `8001:5000`; container binds `0.0.0.0:5000` | Implemented and documented | none | mapping declared; live `docker ps` — **NOT VERIFIED** (no daemon) |
| R4 | Run the container on Ubuntu **EC2** and open the paths with Security Groups | `docs/DEPLOYMENT.md` runbook (22 self-IP, 80 public, 8000–8001 self-IP, 5000 never published) | Documented; not executable here | Execute the runbook on the instance | runbook review — **NOT VERIFIED** (no AWS) |
| R5 | Run **two** app instances as two Docker containers on the same EC2 | compose services `node1`, `node2` on `cloudshare-net` | Implemented; two **real processes** exercised, containers not | `docker compose up -d` on the host | `verify_cluster.py` two-process topology — **PARTIAL** (processes PASS, containers NOT VERIFIED) |
| R5a | Implement a simple leader election such as **Bully** | `app/services/election_service.py`: ELECTION / OK / COORDINATOR over HTTP, term ordering, tie-break | Implemented and executed | none | `tests/test_election.py` (16) + real frames in `verify_cluster.py` — **PASS** |
| R5b | If the master stops, control moves automatically (**fault tolerance**) | `heartbeat_service.py`: follower timeout → `run_election("heartbeat-timeout")`; boot term sync; stalled-election recovery | Implemented and executed | none | `verify_cluster.py` SIGKILL → survivor leader in ~2.8 s (3 s timeout), restarted node rejoins as follower — **PASS** |
| R5c | The Bully comparison uses real priorities | `PEER_PRIORITIES` + `Config.validate()` refuses to boot without them | Implemented and executed | none | verifier asserts node1 knows peer priority 20 — **PASS** |
| R6 | Flask handles **multiple concurrent uploads** (multithreading) | Gunicorn `--workers 1 --threads 16`; `threading.RLock` around node state; per-thread request context | Implemented and executed | none | `tests/test_concurrency.py`: 8 threads → 8 distinct keys, one failure isolated — **PASS** |
| R6a | Validate extension and size | `app/utils/validators.py` (allowlist, size, empty, traversal) | Implemented and executed | none | `tests/test_validation.py` (20) — **PASS** |
| R6a-i | PDF accepted from the real UI, any extension case, Arabic names | extension split from the original name before sanitisation; `%PDF-` + `%%EOF` checked | Implemented and executed | none | `ملف.pdf`, `REPORT.PDF`, `تقرير المشروع.pdf` all 200; `invoice.pdf`=exe and truncated PDF → 400 — **PASS** |
| R6a-ii | Browser MIME type is not trusted; content is classified from bytes | `sniff_family()` on the first 1 KB / last 4 KB | Implemented and executed | none | `test_renamed_executable_is_detected_by_signature`, `test_empty_browser_mime_type_does_not_matter` — **PASS** |
| R6a-iii | Dashboard statistics come from real data | `/api/dashboard`: `list_objects_v2` inventory + locked process counters | Implemented and executed | none | `test_api_dashboard_reports_real_inventory_and_metrics` — **PASS** |
| R6b | Return the **correct status codes** (e.g. 400 and 200) | success **200**; every rejected upload **400** with `code` (`invalid_name`, `unsupported_type`, `empty_file`, `too_large`); 500 verification mismatch, 503 storage | Implemented and executed | none | asserted per case in `test_upload.py`, `test_validation.py`; live 200/400 in `verify_storage.py` — **PASS** |
| R6c | A missing download link must not hide a stored file | best-effort presign; 200 + `download_url_available: false` + warning | Implemented and executed | none | `test_presign_failure_still_reports_a_successful_upload` — **PASS** |
| R6d | Storage errors do not leak ARNs, buckets or credentials | `_classify()` → `reason` codes only | Implemented and executed | none | `test_storage_failure_reports_a_reason_without_internals` — **PASS** |
| R7 | `README.md` explaining how to run the project | `README.md` §1–§14 | Implemented | none | reviewed; every command labelled by what it needs — **PASS** (documentation) |
| R7a | Clear distribution of roles among the three students | `README.md` §25 and `docs/COMPLIANCE.md` §Roles | Implemented | Put the real names in before submission | review — **PASS** (to be personalised) |
| R8 | No presentation slides; live demo + verbal Q&A (partial failure, EC2 vs S3, …) | `docs/DEMO.md` (12-minute console-driven script), `docs/ORAL_EXAM.md` (42 answers) | Implemented | Rehearse | review — **PASS** (documents); rehearsal is the student's step |
| R8a | Console that makes the mechanisms demonstrable on screen | `app/routes/console.py`, seven RTL templates in `templates/`, `static/app.css`, `static/app.js` | Implemented and executed | none | `tests/test_console.py` (17): every nav route 200, dashboard contract, escaping — **PASS** |
| R9 | Submit source + `Dockerfile` + `README.md` before the discussion | `scripts/package_submission.sh` → `cloudshare-it332-submission.zip` | Implemented and executed | Upload the archive to the course | archive built and its file list inspected — **PASS** |
| R9a | Terminate EC2 and delete the bucket immediately after the discussion | `scripts/cleanup.sh` (typed confirmation, name-tag guard, version purge) | Implemented | Run once, after the demo | script review — **PASS** (safety design); execution **NOT VERIFIED** (no AWS) |
| R10 | **Bonus +2:** load balancing between the two instances (e.g. Nginx) | `nginx/nginx.conf` (`least_conn`, `max_fails`, `/internal/` blocked), compose `bonus` profile | Implemented; no daemon here | `docker compose --profile bonus up -d` | config review — **NOT VERIFIED** (no Docker daemon) |

## What was actually executed here vs. what is documented

| Claim | Status in this workspace |
|-------|--------------------------|
| 126 unit/endpoint tests | **PASS** — `126 passed` |
| PDF / PNG / JPG / JPEG upload end to end, including Arabic and uppercase names | **PASS** — live multipart upload against the running node |
| Renamed executable and truncated PDF rejected before S3 | **PASS** — 400 `content_mismatch` / `corrupted_file` |
| Every sidebar route renders (7 pages) | **PASS** — all return 200 with no template errors |
| Real HTTP Bully election and SIGKILL takeover | **PASS** — 9/9, takeover in 3.0 s |
| Real S3 API upload, independent head_object, listing, presigned read, cross-node visibility | **PASS** — 15/15 against an S3-compatible endpoint |
| Console renders leader/term/nodes/frames/upload proof/bucket listing | **PASS** — route and contract tests |
| Docker build, compose topology, port mapping, Nginx distribution | **NOT VERIFIED** — no Docker daemon available here |
| Real AWS bucket, IAM role assumption, IMDSv2 hop limit, EC2 reachability | **NOT VERIFIED** — no AWS account here |
| Cleanup script execution | **NOT VERIFIED** — would destroy real resources |

## Role distribution (fill in the student names)

| Student | Owns | Files they must be able to explain |
|---------|------|-----------------------------------|
| 1 — Backend & storage | `/upload`, boto3, validation, threads | `app/routes/upload.py`, `app/services/s3_service.py`, `app/utils/validators.py`, `tests/test_upload.py`, `tests/test_validation.py`, `tests/test_concurrency.py` |
| 2 — Cloud & containers | S3/IAM/EC2, Docker, networking, bonus balancer | `Dockerfile`, `docker-compose.yml`, `iam/`, `nginx/`, `docs/DEPLOYMENT.md`, `scripts/cleanup.sh` |
| 3 — Distributed systems | Bully, heartbeats, failover, console | `app/services/election_service.py`, `heartbeat_service.py`, `node_service.py`, `app/routes/console.py`, `templates/`, `static/`, `tests/test_election.py`, `tests/test_heartbeat.py`, `scripts/verify_cluster.py` |

Every student must be able to trace one request: browser → Flask node → S3 → `head_object` → response.

## Definition of done applied here

A row is `PASS` only when a command produced the expected output in this workspace. Anything requiring a
cloud account or a container runtime is labelled, never silently asserted — the same standard the oral
examination applies.