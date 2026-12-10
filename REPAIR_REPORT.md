# CloudStore — Repair Report

Technical audit, repair and validation of **CloudStore-IT332-main**.
Scope: repair the existing project in place. No rebuild, no mock, no removed feature.

- Project root: `cloudstore/`
- Tracked files: 74
- Files modified in this repair round: 9 (+445 / −45 lines)
- Test suite: **104 passed** (was 102 before the two regression tests added here)
- Repair date: 2026-12-10

---

## 1. Method

1. Inventory the repository and read every module that the ten official requirements
   depend on: configuration, storage, upload route, distributed layer, Docker assets,
   IAM policies, Nginx configuration, scripts, tests and documentation.
2. Compare the implementation against each official requirement and each of the four
   additional repair tasks (A environment, B cleanup script, C Nginx bonus, D security).
3. Reproduce suspected defects with a real process rather than by reading code.
4. Repair the offending source file, keeping the existing architecture and file layout.
5. Re-run compile, unit, integration and live multi-process checks.
6. Record the outcome, including everything the sandbox could not execute.

Nothing was rewritten from scratch and no working module was replaced.

---

## 2. Defects found and corrected

### R1 — Cluster membership invented phantom nodes (functional bug, high impact)

| | |
|---|---|
| **Files** | `app/distributed/node.py`, `app/distributed/bully.py` |
| **Symptom** | In a two-node cluster the API reported **3 members**: the local node, the real peer, and an extra entry `{"node_id": "peer-2", "url": "2", "alive": false}`. |
| **Root cause** | The membership table is keyed by **peer URL**, but internal frames identify their sender only by **node ID** (`leader_id` in a heartbeat and COORDINATOR frame, `candidate` in an ELECTION frame). `mark_peer_seen("2", ...)` therefore inserted a *new* dictionary key `"2"` next to the configured key `"http://cloudstore-node2:5000"`. |
| **Why it mattered** | `total_members` and `alive_members` drive the cluster view, the health label and the Split Brain warning. A phantom member made the cluster permanently look degraded and mislabelled the two-node topology. |
| **Correction** | Added an explicit identity map to `NodeState`: `register_peer_identity(peer_url, node_id)`, `resolve_peer(peer_or_id)` and a `node_id=` argument on `mark_peer_seen`. Unknown identities are ignored instead of being inserted; with exactly one configured peer the mapping is unambiguous and is learned automatically. `fetch_status`, `handle_election` and `handle_heartbeat` now pass the sender identity through. |
| **Verification** | Live two-node run: `/api/cluster/status` reports exactly `members: [1, 2]`, `alive_members: 2`, `total_members: 2`. Confirmed on both nodes after leader failover and after node recovery. |

### R2 — Production could fall back to the container filesystem (configuration safety)

| | |
|---|---|
| **Files** | `app/services/s3_service.py`, `app/config.py`, `tests/test_s3.py` |
| **Symptom** | `Settings.validate()` rejected `ENVIRONMENT=production` with a non-S3 backend, but the storage singleton had no guard of its own. Any process that bypassed the factory check — a script importing `get_storage()`, a future entry point — would silently write documents into the container's ephemeral disk. |
| **Root cause** | The production rule existed only at startup validation; the storage factory chose the backend from `Config.STORAGE_BACKEND` alone. |
| **Correction** | `get_storage()` now raises `StorageUnavailable` when `is_production()` is true and the backend is not `s3`. `Config.is_production()` was also corrected to read the class attribute (`cls.ENVIRONMENT`) instead of the module-level settings snapshot, so the predicate cannot disagree with the rest of `Config` after `Config` is patched or re-derived. |
| **Verification** | New regression tests `test_production_refuses_local_storage_backend` and `test_production_validation_lists_local_backend_problem`; full suite green. |

### R3 — Node 2 could not boot without node 1 (availability flaw in orchestration)

| | |
|---|---|
| **File** | `docker-compose.yml` |
| **Symptom** | `node2` declared `depends_on: node1: condition: service_healthy`. If node 1 was down, node 2 refused to start — precisely the "single survivor must take over" case the Bully requirement asks to demonstrate. |
| **Correction** | Removed the dependency between the two replicas. Node 2 is documented as an independent replica; the election layer, not Compose, handles absence. |
| **Verification** | Compose model parsed and inspected programmatically; the dependency graph now shows no edge between `node1` and `node2`. |

### R4 — Missing health checks on the node services and on Nginx

| | |
|---|---|
| **Files** | `docker-compose.yml`, `nginx/nginx.conf` |
| **Symptom** | The image had a `HEALTHCHECK`, but the Compose services did not declare one, so `docker compose ps` could not report per-service health, and the Nginx service had no health signal at all. |
| **Correction** | Explicit `healthcheck` blocks on `node1`, `node2` (curl against `/api/health`) and `nginx` (wget against `/nginx-health`). The Nginx health endpoint already existed in the config; it is now wired into Compose. |
| **Verification** | Nginx `/nginx-health` returned `ok` in the live proxy test; Compose health blocks validated by parsing the model. |

### R5 — Nginx dependency could block startup indefinitely

| | |
|---|---|
| **File** | `docker-compose.yml` |
| **Symptom** | A plain `depends_on` list only waits for the container to be *created*, but the intent was unclear and would break if someone "fixed" it to `service_healthy`. |
| **Correction** | `condition: service_started` for both upstreams, with a comment explaining why health-gating is wrong here: the balancer must come up while a node is still booting, and the upstream already uses `max_fails=2 fail_timeout=10s` plus `proxy_next_upstream`. |
| **Verification** | Live test with one node killed: 6/6 requests returned 200 in ≤3 ms, and an upload through the balancer succeeded on the surviving node. |

### R6 — `scripts/cleanup.sh` did not meet the teardown specification

| | |
|---|---|
| **File** | `scripts/cleanup.sh` |
| **Symptom** | The old script accepted only `--aws`, never accepted an instance ID, never terminated or waited for the instance, would **fail** on a versioned bucket (it called `aws s3 rm --recursive` and then `delete-bucket`, while `aws_provision.sh` enables versioning), had no dry-run mode, and did not verify the region. |
| **Correction** | Rewritten: `--aws`, `--dry-run`, `--bucket`, `--region`, `--instance-id`, `--no-wait`, `--force`, `--help`. It now verifies the caller identity, compares `get-bucket-location` with `--region`, checks the instance state and its `Name=cloudstore` tag before termination, removes current objects **and** all `Versions` / `DeleteMarkers` in 1000-key batches, deletes the bucket, terminates the instance, optionally waits for `terminated`, and prints the IAM and Elastic IP follow-ups instead of deleting them. |
| **Verification** | `bash -n` clean; `--help` renders the usage block; `./scripts/cleanup.sh --dry-run` performs the local-only path without touching AWS; the AWS path stops with an explicit message when the CLI is absent or the bucket is not supplied. |

### R7 — README missing explicitly named sections; stale test count

| | |
|---|---|
| **Files** | `README.md`, `CLEANUP.md` |
| **Symptom** | The README had 29 sections but no dedicated *Prerequisites*, *Python environment setup* or *Dependency installation* sections, which the documentation requirement enumerates by name. It also advertised `102 passed` after the suite grew to 104. `CLEANUP.md` described the old `--aws`-only invocation. |
| **Correction** | Added §6b Prerequisites, §6c Python environment setup, §6d Dependency installation; corrected the test count and the project-tree annotation; documented the new cleanup flags in both files. |
| **Verification** | Section inventory re-read after the edit; every enumerated README topic now has a named section. |

---

## 3. Suspected issues that turned out to be already correct

These were investigated because they are common failure points. They were **not**
changed, and each was proven correct by execution rather than by reading.

| Suspect | Investigation | Result |
|---|---|---|
| Jinja macro `icon()` used in `base.html` without an import | Rendered `/`, `/documents`, `/monitoring`, `/architecture` with a test client and counted `class="cs-icon"` occurrences | 18 / 12 / 12 / 11 icons, all `200`, no `UndefinedError`. The macro resolves through the child templates' imports; no change needed. |
| Hardcoded AWS credentials | `rg` for `AKIA[0-9A-Z]{16}`, `aws_secret_access_key`, `BEGIN … PRIVATE KEY` across the tree | No matches. `_client_kwargs()` passes only `region_name` and an optional `endpoint_url`. |
| Debug mode in a deployed process | `rg` for `debug=True`, `DEBUG = True`, `app.run(` | Only `run.py` → `app.run(..., debug=False, threaded=True)`. |
| Credential leakage into an HTTP error | Forced an S3 node with a non-existent bucket and no credentials | `503` with `{"error": "storage_unavailable", "message": "The service could not obtain AWS credentials; check the EC2 instance role."}` — no ARN, no account id, no boto exception text. |
| Oversized upload returning the wrong code | Three-megabyte upload against a node with `MAX_UPLOAD_MB=1` | `/upload` → `400 file_too_large`; `/api/upload` → `413 file_too_large`. Exactly the documented contract. |
| Path traversal in an uploaded filename | Uploaded a file named `..evil.txt` | Stored as `documents/doc_.../evil.txt`; the `..` component was stripped. |
| `.env` committed to the repository | `git check-ignore -v .env` | Ignored by `.gitignore:8`. |

---

## 4. Files changed

| File | Change |
|---|---|
| `app/distributed/node.py` | Peer identity map (`_peer_ids`), `register_peer_identity`, `resolve_peer`, `node_id` argument on `mark_peer_seen`; ignored unknown identities; reset on `init`. |
| `app/distributed/bully.py` | `fetch_status`, `handle_election`, `handle_heartbeat` propagate the sender node ID. |
| `app/services/s3_service.py` | `get_storage()` refuses the local backend in production. |
| `app/config.py` | `is_production()` reads `cls.ENVIRONMENT`. |
| `docker-compose.yml` | Health checks on all three services; removed the `service_healthy` gate between replicas; `service_started` for Nginx with rationale. |
| `scripts/cleanup.sh` | Rewritten teardown with dry-run, region and instance verification, versioned-bucket emptying, termination wait, IAM left manual. |
| `tests/test_s3.py` | Two regression tests for the production storage guard. |
| `README.md` | Prerequisites, environment and dependency sections; corrected test count and cleanup usage. |
| `CLEANUP.md` | Corrected helper-script invocation (also removed a duplicated code fence). |

No file was deleted. No module was stubbed. No endpoint was disabled.

---

## 5. Verification executed in this environment

| Check | Command | Result |
|---|---|---|
| Syntax | `python -m compileall -q app run.py scripts tests` | PASS |
| Unit + integration | `python -m pytest -q` | **104 passed** |
| Shell script | `bash -n scripts/cleanup.sh` | PASS |
| Cleanup dry-run | `./scripts/cleanup.sh --dry-run` | PASS (local path, no AWS calls) |
| Compose model | `yaml.safe_load` + structural assertions | PASS — 3 services, all healthy-checked, no replica dependency |
| Nginx config | `nginx -t -c <rendered test config>` | PASS (`syntax is ok`, `test is successful`) |
| Live load balancing | nginx 1.27.5 on :8099 → nodes on :8000/:8001 | PASS — 20 requests split 11/9 across the two upstreams |
| Upload through balancer | `curl -F file=@… :8099/upload` | PASS — `200`, `served_by=2` |
| Internal frame via balancer | `POST :8099/internal/heartbeat` | PASS — `403` |
| Two-node election | nodes with priorities 10 / 20 | PASS — node 2 elected, `term 2`, both agree |
| Leader failover | `kill -9` the leader | PASS — node 1 leading, `term 3`, state `stable` |
| Node recovery | restart node 2 | PASS — node 2 reclaimed leadership, `term 4`, 2/2 members |
| Concurrent uploads | 20 parallel uploads, 10 at a time | PASS — 20× `200`, 20 unique ids, sizes preserved |
| Validation matrix | missing / `.exe` / empty / 3 MB | PASS — `400`, `400`, `400`, `400`+`413` |
| S3 unavailable | `STORAGE_BACKEND=s3` with a non-existent bucket, no credentials | PASS — `503 no_credentials`, sanitised message |

---

## 6. Verification this environment could not execute

These are **not** claimed as verified. The code and configuration exist and were
validated structurally, but the sandbox has no Docker daemon, no AWS credentials and
no network path to AWS.

| Not executed | Reason | What was done instead |
|---|---|---|
| `docker build -t cloudstore:latest .` | `docker: command not found` | Dockerfile read and asserted: `python:3.12-slim`, non-root `USER cloudstore`, `EXPOSE 5000`, Gunicorn `--workers 1 --threads 16`, `HEALTHCHECK` on `/api/health`. |
| `docker compose config` | no Compose plugin | YAML parsed with PyYAML and asserted: service set, health checks, no `service_healthy` gate between replicas, `nginx` in the `lb` profile. |
| `docker compose up -d --build`, `docker compose ps` | same | Replaced by two real Flask processes on :8000/:8001 plus a real nginx 1.27.5 in front — the same topology the Compose file describes. |
| Live S3 upload / `head_object` proof | no AWS credentials, no AWS network | S3 code path exercised with `moto` in `tests/test_s3.py`; the unavailable-bucket path proven live. `scripts/verify_upload_s3.py` remains the command to run on EC2. |
| EC2 deployment, IMDSv2 role resolution, Security Groups | no AWS account access | `iam/*.json`, `scripts/aws_provision.sh`, `scripts/ec2_bootstrap.sh` and `docs/DEPLOYMENT.md` reviewed; `Settings.validate()` proven to reject a bad production environment. |
| `aws sts get-caller-identity` inside a container | no AWS | script prints the command and fails clearly when the CLI is missing. |

`pip check` reports four conflicts in this shared sandbox interpreter:
`aiobotocore` wants `botocore<1.31.18` (the project pins 1.34.144),
`pytest-asyncio` wants `pytest>=8.4` (the project pins 8.2.2),
`streamlit` wants `rich<14`, `zhipuai` wants `pyjwt~=2.8.0`.
None of these packages are project dependencies and none of the conflicts involve
`requirements.txt`; they come from unrelated software pre-installed in the image.

---

## 7. Status

The project builds, serves, uploads, validates, elects, fails over and recovers, and
the load balancer distributes and survives a node loss. The remaining gaps are
environmental (Docker, AWS), not code defects, and are listed above with the exact
command that closes each one.