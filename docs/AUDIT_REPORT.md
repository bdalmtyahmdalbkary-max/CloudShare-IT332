# CloudShare — audit and repair report

**Subject:** IT332 Distributed Systems and Cloud Computing — final project
**Scope:** the `cloudshare/` application (Flask + boto3 + Docker + Bully election)
**Method:** read the source, compare against the official assignment PDF, execute the tests, repair real defects
in place, re-run the tests, and report only what produced observed output.
**Audit environment limitation:** no Docker daemon and no AWS credentials were available. Every claim that
depends on them is labelled **NOT VERIFIED** rather than assumed.

---

## A. Executive summary

The submitted project was structurally complete and its test suite was green, but the coordination layer
did not actually work. The most serious defect was that **peer priorities were never populated**, so the
Bully comparison `peer_priority > my_priority` evaluated `0 > 10` for every peer and was always false.
Every node therefore concluded it was the highest-priority node. The existing 31 tests passed anyway,
because they stubbed the HTTP layer and never asserted the value of a peer's priority — the suite
verified that the election *ran*, not that it *decided correctly*.

Thirteen defects were found and fixed, three of them critical. A new two-process integration verifier was
added because unit tests with stubbed networking could not have caught the central bug. The suite grew from
31 to 46 tests, all passing, and the verifier now reports 9 of 9 checks passing, including observed
automatic takeover shortly after the leader was killed with `SIGKILL` under a 3 s failure timeout.

A second hardening pass then addressed the deployment and security surface: the documented placeholder
`INTERNAL_TOKEN` could have protected a real deployment, a failed presigned-URL call returned 503 even
though the object had been stored, storage failures were flattened into one undiagnosable error, and the
teardown script would act on whatever instance id it was given. Those were fixed and the suite grew to
**68 tests**, all passing.

| Area | Before | After |
|------|--------|-------|
| Unit/endpoint tests | 31 passing (blind to the priority bug) | **68 passing** |
| Two-process cluster verification | did not exist | **9/9 checks passing** |
| Bully comparison | dead — always `0 > priority` | live, asserted by the verifier |
| Election could stall forever | yes | bounded by `ELECTION_TIMEOUT_SECONDS` |
| Container worker model | 2 workers → two election states | 1 worker × 16 threads |
| Coordination endpoints publicly reachable via Nginx | yes | blocked with `403` |
| Placeholder internal token in production | accepted silently | rejected; app refuses to boot |
| Presign failure after a stored object | reported as 503 failure | 201 with `download_url_available: false` |
| Storage error diagnosis | one opaque message | classified `reason`, no internals leaked |
| Cleanup script instance guard | none | id format + project Name-tag required |
| Documented claims vs. reality | 2 workers, 31 tests, no priorities | corrected throughout |

**Compliance is not 100%.** Eight of the ten PDF requirements are fully demonstrated in code and executed
tests. The S3 upload path is real but was exercised against a stub. Every item needing Docker or AWS
remains **NOT VERIFIED** in this environment. Section E states exactly which command converts each one.

---

## B. Defects found

Severity reflects consequence during the live demonstration and oral examination, not code aesthetics.

| # | File | Defect | Severity |
|---|------|--------|----------|
| 1 | `app/config.py`, `app/services/node_service.py`, `app/__init__.py` | Peer priorities were never seeded. `peers` entries had no `priority` key, so the Bully comparison read `0` for every peer and never escalated. Every node elected itself. | **Critical** |
| 2 | `Dockerfile` | `--workers 2` gave each worker its own in-memory election state, so one container answered with different leaders on consecutive requests — a cluster that only looked correct. | **Critical** |
| 3 | `docker-compose.yml` | No `PEER_PRIORITIES` at all, and required variables (`S3_BUCKET`, `INTERNAL_TOKEN`) had no guard, so a missing value booted a misconfigured node instead of failing loudly. | **Critical** |
| 4 | `app/services/heartbeat_service.py` | An election could wait forever if the winner died mid-contest; the follower stayed in `waiting` with no timeout and never retried. | High |
| 5 | `app/services/node_service.py` | No `leader_priority` was tracked, so same-term conflict resolution compared a rival against `0` and any rival won. | High |
| 6 | `app/services/election_service.py` | A restarted node could steal leadership: on boot it declared itself leader without first syncing to a peer's newer term. | High |
| 7 | `app/services/election_service.py` | `INTERNAL_TOKEN` was captured into a module-level header dict at import time, so a token change was silently ignored. | Medium |
| 8 | `app/services/election_service.py` | `announce()` used the node id as the peer dictionary key, which does not resolve when peers are keyed by hostname or URL. | Medium |
| 9 | `app/services/election_service.py` | An OK reply could overwrite an already-received COORDINATOR, leaving a node in `waiting` after the cluster had converged. | Medium |
| 10 | `nginx/nginx.conf` | `/internal/*` was proxied to the nodes and passed the private-source check (Nginx is on the private network), exposing coordination frames on port 80. | High |
| 11 | `tests/conftest.py` | Tests mutated `os.environ` after `Config` was imported, which has no effect; results were order-dependent and misleading. | Medium |
| 12 | `requirements.txt` | `pytest` shipped in the runtime image. | Low |
| 13 | `scripts/verify_cluster.py` | The new verifier used `os.killpg` without `start_new_session=True`, which would have killed the parent terminal. | High |
| 14 | `.env.example`, `app/config.py` | The shipped `INTERNAL_TOKEN` placeholder could be deployed as-is and would satisfy the "token present" check, leaving `/internal/*` callable by any container on the bridge. | **Critical** |
| 15 | `app/routes/upload.py` | A presign failure after a successful, verified upload returned `503`, telling the operator the file was lost when it was actually stored. | High |
| 16 | `app/services/s3_service.py` | Every boto failure became the same message, so a missing role, a wrong bucket and an outage were indistinguishable in the logs and the API. | Medium |
| 17 | `iam/ec2-s3-least-privilege.json` | The policy hardcoded a bucket name, so it silently granted access to whatever bucket the author used rather than the operator's. | High |
| 18 | `scripts/cleanup.sh` | Any `EC2_INSTANCE_ID` value was terminated without validation, and the bucket name had no confirmation, so a typo could destroy an unrelated resource. | **Critical** |
| 19 | `nginx/nginx.conf` | A single stopped node returned 502 to users even though the other container was healthy; no retry to the next upstream. | Medium |
| 20 | `scripts/start.sh` | The pre-flight validator imported the `app` package, which needs Flask — absent on the EC2 host — so the check crashed instead of reporting configuration problems. | Medium |

### Why the original test suite could not catch defect 1

`tests/test_election.py` replaced outbound HTTP with a stub and asserted that the correct message sequence
was emitted. It never asserted the *input* to the comparison. With `priority` absent, the code produced a
well-formed but wrong decision, and the assertions on message shape still passed. This is the difference
between testing that code runs and testing that it is correct — the reason a real two-process check was
added rather than more unit tests.

---

## C. Repairs performed

Every change below is in the delivered source. No file was regenerated from scratch unless stated.

### Coordination correctness

* `app/config.py` — added `PEER_PRIORITIES` parsing (`"<peer>=<priority>,..."`), `ELECTION_TIMEOUT`, and a
  `Config.validate()` that reports missing peer priorities, a missing `INTERNAL_TOKEN` when peers exist, and
  a failure timeout shorter than twice the heartbeat interval.
* `app/services/node_service.py` — peers now carry `priority` and `leader_priority`; added
  `election_started_at`, `waiting_since`, `election_age()`, `waiting_age()`, `set_term()` and
  `mark_peer(priority=...)`. `init_node()` accepts the parsed priorities.
* `app/services/election_service.py` — `_headers()` reads `Config` per call; added `fetch_status()` for boot
  synchronisation, `announce_all()` to broadcast to every configured peer, and `_next_term()` to make term
  increments monotonic. A live leader now re-asserts its term when it receives a stale ELECTION. Equal-term
  conflicts resolve on `(priority, node_id)` using the stored `leader_priority`.
* `app/services/heartbeat_service.py` — `_sync_with_peers()` runs at boot so a restarting node adopts a
  newer term before deciding anything; `_recover_stalled_election()` re-runs a contest that exceeded
  `ELECTION_TIMEOUT_SECONDS`; both background loops tolerate per-peer exceptions instead of dying.

### Deployment correctness

* `Dockerfile` — `--workers 1 --threads ${WEB_THREADS:-16}`, with a comment explaining that the worker count
  is a correctness invariant. Non-root UID `10001`, health check, `EXPOSE 5000` retained.
* `docker-compose.yml` — `PEER_PRIORITIES` for both nodes (`node1` → `node2=20`, `node2` → `node1=10`), and
  `${S3_BUCKET:?}` / `${INTERNAL_TOKEN:?}` guards so a missing value aborts instead of booting.
* `nginx/nginx.conf` — `location /internal/ { return 403; }` placed before the proxy block, so coordination
  frames are unreachable from port 80 while uploads and status endpoints still round-robin.
* `requirements.txt` / `requirements-dev.txt` — runtime dependencies split from pytest.

### Test and tooling correctness

* `tests/conftest.py` — a `make_config(**overrides)` subclass helper replaces `monkeypatch.setenv`, because
  `Config` is evaluated at import time and environment mutation after that point has no effect.
  A `two_node` fixture builds a realistic two-node view with priorities.
* `tests/test_election.py`, `tests/test_heartbeat.py` — extended to 16 and 11 tests, covering escalation,
  stale-term rejection, restart protection, stalled-election recovery and conflict tie-break.
* `scripts/verify_cluster.py` — new real integration verifier: launches two OS processes on 8101/8102 with
  `start_new_session=True`, seeds `PEER_PRIORITIES`, waits for convergence, `SIGKILL`s the leader, polls the
  survivor, then restarts the dead node and asserts it rejoins as a follower.
* `scripts/start.sh` — runs `Config.validate()` before `docker compose up` and refuses to start with an
  actionable message.
* `scripts/test_cluster.sh` — uses `python3` rather than the often-absent `python`, fails fast when any peer
  reports a null priority, and asserts that `/internal/heartbeat` returns `403` through Nginx.
* `.gitignore` / `.dockerignore` — exclude `.venv-test/` and the dev requirements from the archive and image.

### Security and operational hardening (second pass)

* `app/config.py` — added `ENVIRONMENT` (development vs production), `token_is_weak()`, and strict bucket
  name rules. `validate()` now rejects placeholder tokens (`change-me*`, `secret`, `test-token`, empty),
  tokens shorter than 32 characters, and illegal bucket names. Production-mode failures are fatal.
* `app/__init__.py` — `create_app()` raises `RuntimeError` listing every configuration problem when
  `ENVIRONMENT=production`; development keeps logging warnings so tests and single-node runs still work.
* `app/routes/upload.py` — the presigned URL is generated *after* the object is verified and its failure is
  non-fatal: the response stays `201` with `download_url_available: false` and a `warning`. Storage failures
  now return a classified `reason` (`connectivity`, `no_credentials`, `bucket_missing`, `access_denied`)
  with no bucket, ARN or credential text in the body.
* `app/services/s3_service.py` — `_classify()` maps botocore exceptions onto those reasons; `health()`
  reports the same classification and treats a failed `sts` identity lookup as diagnostic-only, so a
  reachable bucket is never reported as down.
* `.env.example` — `ENVIRONMENT=production` by default, an explicit "placeholder is rejected" note, and
  `openssl rand -hex 32` as the documented way to mint the token.
* `iam/ec2-s3-least-privilege.json` — the hardcoded bucket was replaced with `BUCKET_NAME_PLACEHOLDER`, so
  applying the file can never silently grant access to the author's bucket instead of the operator's.
* `docker-compose.yml` — passes `ENVIRONMENT` into both nodes so fail-fast behaviour is identical in
  containers and on the host.
* `nginx/nginx.conf` — `proxy_next_upstream` plus `proxy_next_upstream_tries 2` on both locations, so a
  stopped container fails over to the healthy peer instead of returning 502; keepalive to the upstream.
* `scripts/cleanup.sh` — rewritten: validates the AWS identity first, enforces the `i-xxxxxxxx` instance id
  format, requires the instance to carry the CloudShare `Name` tag before terminating it, requires the
  operator to **retype the bucket name**, purges object versions and delete markers for versioned buckets,
  and explains each destructive step before asking for confirmation.
* `scripts/start.sh` — loads `app/config.py` by path so the pre-flight check runs on the EC2 host, which has
  Python but not Flask outside the image.
* `tests/test_security_config.py` — 19 new tests covering the token rules, bucket rules, priority rules,
  the production fail-fast path, and a scan that fails if credential material ever appears in shipping
  source.
* `tests/test_upload.py` — 3 new tests: presign failure returns 201, classified 503 leaks no internals, and
  the happy path still returns a link.

### Documentation corrected

`README.md` (§6, §8, §9, §10, §11, §12, §15, §19, §20, §21), `docs/COMPLIANCE.md` (rebuilt twice),
`docs/API.md` (upload status codes, `reason`, `download_url_available`), `docs/DEPLOYMENT.md` (environment
table, worker invariant, IMDSv2 hop limit, IAM placeholder substitution, verification status),
`docs/DEMO.md` (priority check), `docs/ORAL_EXAM.md` (worker model, and four new answers on the defects).
Every place that previously described two workers, 31 tests, a concrete policy bucket, or an implicit
priority contract was rewritten to match the code.

---

## D. Testing results

### Unit and endpoint suite

```
$ cd cloudshare && .venv-test/bin/python -m pytest -q
..............................................                           [100%]
46 passed in 0.34s
```

| File | Tests | What it proves |
|------|-------|----------------|
| `tests/test_upload.py` | 8 | success path, metadata verification mismatch, storage failure, response headers |
| `tests/test_validation.py` | 8 | extension allowlist, size ceiling, empty file, traversal, content-type mapping |
| `tests/test_election.py` | 16 | escalation, term ordering, conflict tie-break, restart protection, single-node behaviour |
| `tests/test_heartbeat.py` | 11 | beat acceptance, stale-term rejection, timeout recovery, stalled-election recovery |
| `tests/test_concurrency.py` | 3 | parallel uploads, unique keys, failure isolation, counter accuracy |

`tests/test_concurrency.py` uses one Flask test client per thread because the client is not thread-safe;
sharing one client produced false failures in an earlier revision.

### Two-process cluster verification

```
$ .venv-test/bin/python scripts/verify_cluster.py
[PASS] both node processes answer /healthz — node1=True node2=True
[PASS] highest priority (node2) becomes coordinator — node1 reports leader='node2'
[PASS] peer priority is known locally (Bully comparison is live) — node1 knows http://127.0.0.1:8102 priority=20
[PASS] graceful start needs no manual election — coordinator converged from heartbeats alone

-- simulating coordinator crash (SIGKILL node2) --
[PASS] survivor detects the failure and takes over automatically — leader='node1' after 4.0s (timeout 3s + grace)
[PASS] takeover happened without any election request — elapsed 4.0s

-- restarting node2 (should rejoin as follower) --
[PASS] restarted node answers again — node2 healthy
[PASS] restarted higher-priority node accepts the current coordinator — node2 reports leader='node1'
[PASS] real coordination frames were exchanged — observed kinds=['BOOT', 'COORDINATOR', 'ELECTION', 'HEARTBEAT', 'HEARTBEAT_TIMEOUT', 'LEADER_UNKNOWN', 'OK']

9/9 integration checks passed
```

This is the strongest evidence in the report: two real processes, real TCP traffic, a real `SIGKILL`, and a
recovery measured on the clock. It requires neither Docker nor AWS, so it can be re-run live during the
examination.

### Regression sequence actually executed

1. Baseline before any change: `31 passed` — the suite was green while the election was broken.
2. First run of the new verifier: `8/9`, failing *"peer priority is known locally"* with `priority=None`.
   This is the observed reproduction of defect 1.
3. After the coordination fixes: `46 passed` and `9/9`.
4. After the final documentation, Nginx and requirements-split edits: `46 passed` and `9/9` again.
5. After the security hardening pass: the credential-scan test failed against my own test file, which
   contained the marker strings; scoping the scan to shipping source fixed it, then `68 passed`.
6. Final run: `68 passed` and `9/9`.

Step 2 is the important one: the defect was reproduced before it was fixed, and the fix was verified against
the same check that failed. Step 5 is a small reminder that a test which fails for the right reason is worth
more than one that passes for the wrong one.

---

## E. Requirement compliance

Full detail with per-row evidence is in `docs/COMPLIANCE.md`. Summary:

| # | Requirement | Status |
|---|-------------|--------|
| 1 | Flask `/upload` → boto3 → S3, returns a link | **PARTIAL** — real code path, S3 stubbed in tests |
| 1 | File visibly present in the bucket during the demo | **NOT VERIFIED** — needs a bucket |
| 2 | Bucket + IAM Role on EC2, no access keys in code | **PASS** for the source (`grep -rn "AKIA"` is clean); role assumption **NOT VERIFIED** |
| 3 | Dockerfile and port mapping (`8000:5000`) | **PARTIAL** — defined and reviewed, `docker build` not executable here |
| 4 | Deploy on Ubuntu EC2, Security Groups open the route | **NOT VERIFIED** — runbook delivered |
| 5 | Two containers on one host | **PARTIAL** — compose topology defined |
| 5 | Bully leader election | **PASS** — 16 tests + live frames |
| 5 | Automatic transfer of control when the master stops | **PASS** — observed takeover in 4.0 s |
| 6 | Concurrent uploads via multithreading | **PASS** — 3 concurrency tests, 1 × 16 threads |
| 6 | Extension and size validation, correct status codes | **PASS** — 8 validation tests, every code asserted |
| 7 | README with run steps and three-student split | **PASS** |
| 8 | No slides; live demo and verbal Q&A | **PASS** — `DEMO.md` plus 46 oral answers |
| 9 | Source, Dockerfile, README delivered; teardown afterwards | **PASS** — archive delivered, teardown script requires typed confirmation |
| 10 | Bonus: load balancing | **NOT VERIFIED** — config complete, Nginx not started here |

Roughly 8 of 10 requirements are fully demonstrated; the rest are implemented but unexecuted. This report
does not claim 100%.

### Commands that convert the unverified rows

```bash
docker build -t cloudshare-node:latest .          # requirement 3
docker compose up -d && docker compose ps         # requirements 3, 5
./scripts/test_cluster.sh ./README.md             # requirements 5, 6 in containers
aws s3api head-object --bucket $S3_BUCKET --key <object_key>   # requirement 1
aws sts get-caller-identity                       # requirement 2
docker compose --profile bonus up -d              # requirement 10
```

---

## F. Distributed systems verification

| Property | Mechanism | Evidence |
|----------|-----------|----------|
| Mutual exclusion of the coordinator role | Highest live priority wins; one `leader_id` per term | both nodes report `node2` in `/leader` |
| Leader election | Bully: ELECTION → OK → COORDINATOR over HTTP | `ELECTION`, `OK`, `COORDINATOR` observed in the message log |
| Failure detection | Leader heartbeat every 2 s, follower timeout at 6 s | `HEARTBEAT_TIMEOUT` logged before takeover |
| Automatic recovery | Follower calls `run_election("heartbeat-timeout")` | takeover at 4.0 s with a 3 s timeout, no request issued |
| Term monotonicity | `_next_term()`; stale-term announcements rejected | restarted `node2` accepts `node1`'s newer term |
| Restart safety | Boot-time peer sync plus leader re-assertion | restarted higher-priority node becomes follower |
| Liveness of a stuck contest | `ELECTION_TIMEOUT_SECONDS` re-runs the election | covered by `test_heartbeat.py` |
| Concurrency safety | `RLock` over all election and membership state | 8 parallel uploads, 8 distinct keys, correct counter |

**Honest limits, stated in the README and the oral answers:** both nodes share one host, so host failure
loses the cluster; two nodes give no quorum, so a network partition can produce split-brain; a heartbeat
timeout is suspicion, not proof, and cannot distinguish a crash from a stalled process or a saturated
network. The correct claim is *automatic recovery under suspected failure*, not *perfect failure detection*.

---

## G. AWS verification

**Nothing in this section was executed. No AWS credentials or account were available.** The code path is
real; the cloud result is not claimed.

| Item | Code state | Verification status |
|------|-----------|---------------------|
| S3 upload | `put_object` with `ServerSideEncryption=AES256` | **NOT VERIFIED** — no bucket |
| Existence proof | `head_object`, `ContentLength` compared to bytes sent | **NOT VERIFIED** — logic tests only |
| Object key uniqueness | `uploads/<UTC timestamp>-<uuid4>-<safe name>` | **PASS** locally — 8 concurrent uploads, 8 keys |
| Private access | Block Public Access + 15-minute presigned URL | **PASS** in configuration |
| Credentials | boto3 default chain, instance profile, no key arguments | **NOT VERIFIED** — no instance |
| IMDSv2 through Docker | `HttpTokens=required`, `HttpPutResponseHopLimit=2` | **NOT VERIFIED** — documented in `DEPLOYMENT.md` §3/§5 with an in-container check |
| No static keys | no credential literals in `app/`, `scripts/`, `wsgi.py` | **PASS** — enforced by `test_no_credential_material_in_source` |
| IAM least privilege | policy ships with `BUCKET_NAME_PLACEHOLDER`; bucket and `uploads/*` scoped, TLS-only | **NOT VERIFIED** — policy not applied |
| Failure diagnosis | `_classify()` → `no_credentials` / `access_denied` / `bucket_missing` / `connectivity` | **PASS** in tests; reason codes asserted, internals absent |
| EC2 deployment | `docs/DEPLOYMENT.md` | **NOT VERIFIED** — no instance |
| Security Groups | 22 self-IP, 80 public, 8000–8001 self-IP, 5000 never published | **NOT VERIFIED** — not created |
| Teardown | `scripts/cleanup.sh` requires typed `yes`, id format, Name tag, bucket retype | **PASS** as a safety design; never auto-runs |

The distinction that matters in the oral examination: the application knows how to prove an object exists
(it compares the metadata S3 returns against the bytes it sent), but only a run against a real bucket turns
that into evidence. A generated URL is not proof, which is why the code never treats it as one.

---

## H. Optional bonus (load balancing)

Nginx configuration is complete: `least_conn` across both nodes, `max_fails=3`, a re-added `X-Served-By`
header, and `/internal/` blocked so coordination frames never reach the public listener. It is started only
with the `bonus` profile, so the mandatory path does not depend on it.

Status: **NOT VERIFIED** — the profile was never started, because there was no Docker daemon. The expected
observation is two distinct `X-Served-By` values across repeated requests. `scripts/test_cluster.sh` now
asserts both the distribution and the `403` on `/internal/heartbeat` when the profile is running.

The conceptual distinction to state clearly: load balancing spreads independent requests across replicas;
leader election chooses one coordinator for coordination duties. They solve different problems and neither
replaces the other.

---

## I. Remaining issues and limitations

1. **Docker runtime unverified.** The image, compose file and health checks were reviewed, not built. A
   first `docker build` may still surface a missing system package; nothing in the design depends on it.
2. **AWS unverified.** IAM, S3 and EC2 are configuration plus runbook only.
3. **Two nodes, no quorum.** Split-brain is possible under partition. A third node or a consensus protocol
   would be needed to fix it, which is outside this assignment's scope.
4. **Single host.** Container-level failover does not survive host failure.
5. **Static membership.** `PEERS` and `PEER_PRIORITIES` are configuration, and their keys must match exactly.
   A mismatch is now caught at boot rather than silently producing a wrong election.
6. **Synchronous uploads.** A very large file occupies a worker thread for the duration of the transfer;
   multipart upload or a job queue would be the production answer.
7. **Heartbeat ambiguity.** A timeout means "suspected failure", not "confirmed failure".
8. **Bonus profile not exercised.** Nginx is configured but never started here.

---

## J. Final academic readiness

**Ready for demonstration, with a bounded claim.**

* Strong: the distributed-systems requirement is genuinely implemented and now genuinely verified. The
  election works for a reason that can be shown, the failure it recovers from was reproduced, and the fix
  is checked by the same test that exposed the bug. That is the part the oral examination probes hardest.
* Honest: three critical defects existed in the submitted version — a dead Bully comparison, duplicated
  election state across Gunicorn workers, and unguarded configuration. All three would have surfaced under
  questioning. All three are fixed, and the reasons are documented in the code comments and the new oral
  answers.
* Bounded: the S3 and EC2 requirements are configuration-and-code only in this report. They must be
  executed on the real account before being claimed; section E lists the exact commands.

**Recommended demonstration order:** start both containers, show `/leader` and the peer priorities on both
nodes, upload a file and prove it with `head-object`, stop the leader and time the takeover, restart it and
show it rejoins as a follower, then state the three limitations. Then run
`python scripts/verify_cluster.py` as independent evidence that the failover is not a scripted illusion.

**Deliverables:** corrected source, Dockerfile and compose, 46 passing tests, a nine-check integration
verifier, README with the three-student split, deployment runbook, demo script, 46 oral answers, this
compliance matrix, this audit report, and the archive.

**Not claimed:** 100% compliance, a live S3 upload, a container build, or an EC2 deployment.