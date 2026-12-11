# Final verification report — CloudShare IT332

Every row states what was executed in this workspace. Statuses use only the four
allowed values.

| Status | Meaning |
|--------|---------|
| **PASS** | A command ran here and produced the expected output. |
| **FAIL** | A command ran here and did not produce the expected output. |
| **PARTIALLY VERIFIED** | The mechanism was executed against a substitute (S3-compatible endpoint, two real OS processes instead of containers), or the artefact was reviewed but could not be built here. |
| **NOT TESTED** | Implementation and instructions exist, but this environment has no AWS account and no Docker daemon, so no claim is made. |

## Environment of this verification run

| Item | Value |
|------|-------|
| Python | 3.10.18 in a project virtualenv |
| Dependencies | `flask 3.0.3`, `boto3 1.34.162`, `moto 5.0.28`, `gunicorn 22.0.0`, `pytest 8.3.2` |
| Object storage used | moto S3-compatible endpoint on `127.0.0.1:9100` (and `:9200` for the verifier) |
| AWS account | none |
| Docker daemon | none |

## Requirement matrix

| Requirement | Previous Status | Final Status | Evidence |
|-------------|-----------------|--------------|----------|
| Flask Upload | PASS | **PASS** | `pytest -q` → `126 passed`. Live `POST /upload` on the running node returned `200` with `verified_in_s3: true`, `size_bytes` equal to the sent payload, and a presigned `download_url`. |
| PDF Upload | FAIL | **PASS** | Root cause found: `secure_filename` stripped the extension of any non-ASCII name (`ملف.pdf` → `pdf` → `unsupported_type`). After splitting extension from the original name: `report.pdf`, `SCAN.PDF`, `تقرير المشروع النهائي.pdf` all returned `200` with `content_type: application/pdf` and an object key ending in `.pdf`. `invoice.pdf` containing an executable returned `400 content_mismatch`; a truncated PDF returned `400 corrupted_file`. |
| S3 Integration | PARTIALLY VERIFIED | **PARTIALLY VERIFIED** | `scripts/verify_storage.py` → `15/15`: real `upload_fileobj` → `head_object` → `list_objects_v2` → presigned GET, independent client sees `ContentLength` match, `ServerSideEncryption: AES256`, and byte-identical round trip. Both nodes list the same key set. **Not** executed against a real AWS bucket (no account) — the same code path with `S3_ENDPOINT_URL` empty is what EC2 uses. |
| IAM Role | NOT TESTED | **PARTIALLY VERIFIED** | `iam/render-policy.sh` renders the least-privilege policy and validates the JSON/ARNs; `tests/test_security_config.py` proves no credential material exists in `app/`, `scripts/`, `wsgi.py`, and that `boto3.client("s3")` is called with no key arguments. The bucket is rendered before the policy is attached (deployment order corrected). Attaching it to a real role and calling `aws sts get-caller-identity` was **not tested**. |
| Docker | NOT TESTED | **PARTIALLY VERIFIED** | `Dockerfile` (python:3.12-slim, non-root UID 10001, `curl /healthz` health check, `--workers 1 --threads 16`) and `docker-compose.yml` (`8000:5000`, `8001:5000`, shared bridge, `S3_ENDPOINT_URL` forwarded, Nginx waiting on `service_healthy`) were reviewed and corrected. No Docker daemon here, so `docker build` / `compose up` were **not** executed. |
| EC2 Deployment | NOT TESTED | **NOT TESTED** | `docs/DEPLOYMENT.md` now creates the Security Group **before** the instance and passes its real `sg-…` id to `run-instances --security-group-ids`; IMDSv2 with `HttpPutResponseHopLimit=2` is documented for container credential access. No AWS account, so no step was executed. |
| Leader Election | PASS | **PASS** | `scripts/verify_cluster.py` → `9/9` over real HTTP between two OS processes: higher priority (`node2`, 20) becomes coordinator with no manual election, the peer priority is visible locally (the check that catches a dead Bully comparison), and `ELECTION`/`COORDINATOR`/`HEARTBEAT` frames were observed. `pytest tests/test_election.py` covers term ordering and same-term tie-break. |
| Fault Tolerance | PASS | **PASS** | Same run: `SIGKILL` on the coordinator → survivor reported `leader=node1` after **3.0 s** (timeout 3 s) with **no** election request issued; the restarted higher-priority node rejoined as a follower. `HEARTBEAT_TIMEOUT` and stalled-election recovery are asserted in `tests/test_heartbeat.py`. |
| Multithreading | PASS | **PASS** | `tests/test_concurrency.py`: 8 parallel uploads → 8 distinct object keys, one injected storage failure returns `503` without failing its siblings, and the per-process counter matches the successes. Upload counters are lock-guarded; `NodeState` uses `RLock`. |
| Input Validation | PASS | **PASS** | `tests/test_validation.py` (20) + `tests/test_upload.py` (20): extension allowlist, uppercase extension, Arabic stem, zero bytes, oversize (400 `too_large`), traversal (`../../etc/passwd.txt` → `passwd.txt`), renamed executable (`content_mismatch`), truncated PDF (`corrupted_file`), binary-as-text, and an empty browser MIME type. |
| README | PASS | **PASS** | Updated to the seven-page RTL dashboard, the new `/api/dashboard` contract, the rejection-code table, `126 passed`, and the corrected deployment order. `docs/API.md`, `docs/COMPLIANCE.md`, `docs/DEPLOYMENT.md` and `CHANGELOG.md` were synchronised with the implementation. |
| Nginx Load Balancing | NOT TESTED | **NOT TESTED** | `nginx/nginx.conf` keeps `least_conn`, `max_fails=3 fail_timeout=10s`, `proxy_next_upstream`, and returns `403` for `/internal/` so coordination frames cannot be reached publicly. The compose `bonus` profile now waits for both nodes to be healthy. No Docker daemon here, so request distribution and failover across containers were **not** executed. |

## Test-suite result

```
$ .venv/bin/python -m pytest -q
126 passed in 5.14s
```

Baseline before this round was `95 passed`; 31 tests were added for the PDF fix,
signature validation, upload counters, the dashboard contract and route existence.

## What the redesign changed, without weakening the backend

| Area | Change |
|------|--------|
| Navigation | Seven real routes; no placeholder links. `tests/test_console.py` asserts all six sidebar targets return 200. |
| Statistics | `/api/dashboard` merges `list_objects_v2` (files, bytes, type split) with locked process counters (successes, failures, failure codes). Nothing is seeded; an unreadable bucket renders as "unavailable". |
| Upload UX | Drag-and-drop, file preview (name, size, type icon), progress bar, Arabic success/error messages keyed by rejection code, duplicate-submission guard, per-node history. |
| Upload correctness | Extension taken from the original name; content classified by signature; PDF `%%EOF` check; correct `Content-Type` for S3. |
| Security | `/internal/*` token read from the running app config; private-source check includes loopback; no credential material in source; rejected files never reach S3. |

## Claims deliberately withheld

Real AWS bucket writes, real IAM role assumption, `docker build`/`compose up`,
container port mapping on an EC2 host, and Nginx distribution across two
containers were **not** executed here. The code paths and runbooks exist, and the
substitute executions above exercise the same application logic, but presenting
them as verified AWS results would be false.