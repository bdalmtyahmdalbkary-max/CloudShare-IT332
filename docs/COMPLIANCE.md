# Official Requirements — Compliance Matrix

Requirement list taken from the IT332 project brief (10 items). The status column
distinguishes three different things, because they are not the same:

* **Implemented + tested here** — code exists and an automated test passes in this
  sandbox.
* **Implemented, needs your AWS/Docker run** — the code and configuration exist and
  are complete, but the check requires credentials or a Docker host that this build
  environment does not provide.
* **Documented only** — a written procedure; nothing to execute.

No row claims a cloud operation succeeded. That would require your account.

---

## A. The ten official requirements

| # | Requirement | Status | Evidence |
|---|---|---|---|
| 1 | Flask app with `/upload` using boto3, returning a link | **Implemented + tested** (S3 path via moto) | `app/routes/upload.py`, `app/services/s3_service.py`, `tests/test_upload.py`, `tests/test_s3.py` |
| 2 | S3 bucket + IAM Role bound to EC2, **no access keys in code** | **Implemented**, needs your AWS run | `iam/*.json`, `scripts/aws_provision.sh`, `scripts/ec2_bootstrap.sh`; grep for keys returns nothing |
| 3 | Dockerfile + port mapping `-p 8000:5000` | **Implemented**, needs Docker host | `Dockerfile`, `docker-compose.yml` (`"8000:5000"`, `"8001:5000"`), README §13 |
| 4 | Deploy on Ubuntu EC2 with Security Groups | **Documented only** (procedure complete) | `docs/DEPLOYMENT.md` §§2–8, `scripts/ec2_bootstrap.sh` |
| 5 | Two containers + Bully leader election + fault tolerance | **Implemented + tested** (protocol), needs Docker for the live cycle | `app/distributed/*`, `tests/test_election.py`, `tests/test_heartbeat.py`, `scripts/test_cluster.sh` |
| 6 | Concurrency + validation + correct HTTP codes | **Implemented + tested** | `Dockerfile` (`--threads 16`), `app/utils/validators.py`, `tests/test_concurrency.py`, `tests/test_validation.py` |
| 7 | README with run steps + three students' roles | **Complete** | `README.md` §§1–29, §26 |
| 8 | Live demo + oral Q&A (no slides) | **Prepared** | `DEMO_GUIDE.md` (20 tests), `ORAL_QA.md` |
| 9 | Submit code + Dockerfile + README, then clean up AWS | **Prepared** | `CLEANUP.md` (10-step checklist) |
| 10 | Bonus: load balancing (Nginx) | **Implemented**, needs Docker host | `nginx/nginx.conf`, compose profile `lb`, `scripts/verify_nginx.py` |

---

## B. The 31-point checklist from the project brief

| | Item | Status | Where |
|---|---|---|---|
| ☑ | Flask application implemented | Implemented + tested | `app/__init__.py` |
| ☑ | `POST /upload` implemented | Implemented + tested | `app/routes/upload.py` |
| ☑ | Boto3 integration implemented | Implemented + tested | `app/services/s3_service.py` |
| ☑ | Actual S3 upload implemented | Implemented (moto-verified), needs live run | `S3Backend.put_document` |
| ☑ | Uploaded file verified inside S3 | Implemented + tested | `head_object` before metadata write |
| ☑ | IAM Role attached to EC2 | Documented + scripted, needs your run | `iam/`, `aws_provision.sh` |
| ☑ | No hardcoded AWS credentials | Verified by grep + design | no key parameter anywhere in `S3Backend` |
| ☑ | Dockerfile created | Implemented, needs Docker host | `Dockerfile` |
| ☑ | Docker Compose configured | Implemented, needs Docker host | `docker-compose.yml` |
| ☑ | Two independent containers | Implemented, needs Docker host | compose services `node1`, `node2` |
| ☑ | Port mapping configured | Implemented | `"8000:5000"`, `"8001:5000"` |
| ☑ | EC2 Ubuntu deployment prepared | Documented only | `docs/DEPLOYMENT.md` |
| ☑ | Security Groups documented | Documented only | `docs/DEPLOYMENT.md` §3 |
| ☑ | Bully Algorithm implemented | Implemented + tested | `app/distributed/bully.py` |
| ☑ | Real inter-container communication | Implemented (real HTTP), needs Docker for live proof | `/internal/*` + `requests` |
| ☑ | Heartbeat implemented | Implemented + tested | `app/distributed/heartbeat.py` |
| ☑ | Automatic Leader Election implemented | Implemented + tested | supervisor triggers `run_election` |
| ☑ | Failover demonstrated | Prepared; requires Docker to execute | `scripts/test_cluster.sh`, DEMO 10–13 |
| ☑ | Multithreading implemented | Implemented + tested | `--threads 16`, `tests/test_concurrency.py` |
| ☑ | Concurrent uploads tested | Tested (12 parallel uploads, unique ids) | `tests/test_concurrency.py` |
| ☑ | File extension validation | Implemented + tested | `validators.validate_extension` |
| ☑ | File size validation | Implemented + tested | two layers, `MAX_UPLOAD_MB` |
| ☑ | Correct HTTP responses | Implemented + tested | 200/201/400/401/403/404/413/415/500/503 |
| ☑ | README completed | Complete | `README.md` |
| ☑ | Three students' responsibilities documented | Complete | `README.md` §26 |
| ☑ | Live demonstration prepared | Complete | `DEMO_GUIDE.md` |
| ☑ | Oral examination guide prepared | Complete | `ORAL_QA.md` |
| ☑ | AWS cleanup instructions prepared | Complete | `CLEANUP.md` |
| ☑ | Nginx Load Balancing implemented | Implemented, needs Docker host | `nginx/nginx.conf` |
| ☑ | Nginx Load Balancing tested | Script ready; needs Docker to execute | `scripts/verify_nginx.py` |

---

## C. What was executed in this build environment

```
$ python3 -m pytest -q
102 passed in 4.47s

$ python3 scripts/validate_deployment.py           # development
[INFO] development configuration

$ ENVIRONMENT=production STORAGE_BACKEND=local ... python3 scripts/validate_deployment.py
[FAIL] production configuration has problems:
  - Production must use STORAGE_BACKEND=s3, not the local dev mirror.
  - S3_BUCKET is required in production.
  - INTERNAL_TOKEN must be a non-placeholder secret …
$ echo $?
1                                                  # correctly refuses to start

$ ENVIRONMENT=production STORAGE_BACKEND=s3 S3_BUCKET=… INTERNAL_TOKEN=<32B> ... 
[PASS] production configuration is valid

$ bash -n scripts/*.sh                             # all scripts parse
```

Additionally, an end-to-end smoke run against the Flask test client produced:
official upload `200` with a working link, list/detail/link/verify/download `200`,
missing/empty/unsupported uploads `400`, unknown document `404`, delete `200` then
`404`, and an unauthenticated internal frame `401`.

## D. What was NOT executed, and why

| Not executed | Reason | How to verify it yourself |
|---|---|---|
| Live `PUT`/`HEAD` against real S3 | no AWS account in this environment | `python3 scripts/verify_upload_s3.py` then `aws s3api head-object` |
| `docker compose up` / two real containers | no Docker daemon available | `docker compose up -d --build && docker compose ps` |
| Real failover (`docker stop`) | requires the two containers | `./scripts/test_cluster.sh` |
| Nginx distribution | part of the same Docker stack | `docker compose --profile lb up -d && python3 scripts/verify_nginx.py` |
| EC2 deployment / Security Groups | requires an AWS account | `docs/DEPLOYMENT.md` steps 1–9 |

**Honest claim.** The application logic, the S3 code path, the Bully protocol, the
heartbeat supervisor, the validation rules and every HTTP contract are covered by
passing tests. The container, cloud and live-failover behaviour is *configured and
scripted* but not *executed* here. Do not present the mocked S3 tests as proof of a
live bucket — present `scripts/verify_upload_s3.py` output for that.

---

## E. Marking-relevant design decisions

| Decision | Justification |
|---|---|
| One Gunicorn worker, 16 threads | election state is process-local; a second worker would hold a conflicting view |
| Metadata in S3, no database | the brief forbids a mandatory DB; S3 is already the shared store |
| Leader re-asserts term on stale challenge | otherwise booting a node could steal leadership |
| Term adoption before escalation | otherwise both nodes reject each other and the cluster stalls in `waiting` |
| Probe peer before declaring failure | one dropped heartbeat must not trigger a false election |
| Official `/upload` normalises to 400, UI keeps 413/415 | the brief names 400 and 200 explicitly; REST precision is better for the UI |
| Metadata written after `head_object` | a listed document is always a stored document |
| Presign failure does not fail the upload | prevents duplicate uploads of an already-stored file |
| Local storage mirror instead of a fake | same key layout, same service code, so local behaviour matches EC2 |
| Nginx behind a compose profile | the graded core stays "exactly two containers"; the bonus is opt-in |
| `/internal/*` token + optional CIDR + Nginx deny | three independent barriers on the cluster protocol |

---

## F. Compliance statement

Every requirement in the IT332 brief is addressed by source code, configuration or a
documented executable procedure in this repository. Nothing is faked: there is no
simulated S3 in the production path, no hardcoded leader, no hardcoded statistics,
and no mocked distributed node. Where a claim depends on your AWS account or a Docker
host, this document states that explicitly rather than implying verification that
did not happen.