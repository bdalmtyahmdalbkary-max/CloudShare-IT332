# Final Audit Report

Scope: the delivered CloudStore repository. Method: run the automated suite, inspect
the code for the specific defects this project is prone to, and separate *verified*
from *configured* claims.

---

## 1. Automated test result

```
$ python3 -m pytest -q
102 passed in 4.47s
```

| File | Tests | Focus |
|---|---|---|
| `test_validation.py` | 22 | filenames, traversal, extensions, size, ids, MIME |
| `test_upload.py` | 10 | official 200/400 contract, UI 201/413/415, traversal containment |
| `test_documents.py` | 16 | list, search, filters, detail, link, verify, download, delete, stats, pages |
| `test_s3.py` | 9 | boto3 put/head/list/presign/delete, AES256, health, S3-mode download refusal |
| `test_election.py` | 14 | escalation, OK/NO, re-assertion, stale-term rejection, tie-break, operator token |
| `test_heartbeat.py` | 11 | send, peer death, timeout election, probe rescue, stalled retry, boot sync, takeover |
| `test_concurrency.py` | 4 | 12 parallel uploads, same-filename separation, counters, state under threads |
| `test_integration.py` | 16 | internal token security, seed, headers, cross-node visibility, monitoring shape |

## 2. Defects found and fixed during development

These are recorded because they are exactly the failure modes a reviewer looks for.

| # | Defect | Impact if shipped | Fix |
|---|---|---|---|
| 1 | Official `/upload` reported `code: invalid_request` for an empty file | Still 400 (contract satisfied) but the reason was lost | Validator's own `code` is now propagated |
| 2 | Escalation cooldown was consulted *before* the "do I even have a higher peer" check | The top node could wait for a COORDINATOR that would never arrive, stalling the cluster after a rapid restart | Membership check moved first; cooldown now only suppresses a redundant escalation |
| 3 | MIME type was chosen from a Python `set` | Nondeterministic value stored in metadata; the same file could record `text/csv` or `application/csv` depending on hash order | Explicit `CANONICAL_MIME` mapping |
| 4 | Test fixtures shared the 400 ms escalation cooldown across cases | Tests passed or failed depending on execution order — the most misleading kind of green | `reset_escalation_guard()` in the `app` and `cluster_two_nodes` fixtures |
| 5 | Oversize test patched only the class attribute | Flask read the app config, so the request succeeded and the test was wrong, not the code | Patch `app.config["MAX_CONTENT_LENGTH"]` as well |

## 3. Targeted review of the risky areas

### 3.1 Distributed correctness

| Check | Result | Evidence |
|---|---|---|
| Leader is elected by priority, not hardcoded | ✅ | `run_election` compares `peer_priority`; no `leader = "2"` anywhere |
| Term is monotonic | ✅ | `next_term` increments; `set_term` uses `max`; `follow`/`become_leader` use `max` |
| Stale COORDINATOR rejected | ✅ | `handle_coordinator` → `stale_term` (`test_handle_coordinator_rejects_stale_term`) |
| Equal-term conflict resolved deterministically | ✅ | `(priority, node_id)` comparison → `weaker_claim` |
| Live leader cannot be usurped by a stale contest | ✅ | re-assert branch + test |
| Escalating peer adopts the challenger's term | ✅ | `handle_election` sets term before spawning |
| Lost heartbeat does not cause a false election | ✅ | probe via `fetch_status` before declaring failure |
| Stalled election recovers | ✅ | `_recover_stalled_election` + test |
| Restarting strong node reclaims leadership | ✅ | `sync_with_peers` → `BOOT_TAKEOVER` + test |
| Shared state guarded | ✅ | single `RLock`; snapshots copy under the lock |
| No two nodes simulated in one process | ✅ | real HTTP to peer URLs; `PEERS` is required |

### 3.2 Storage correctness

| Check | Result | Evidence |
|---|---|---|
| Metadata written only after `head_object` succeeds | ✅ | `document_service.create` |
| Stored size mismatch rolls back the object | ✅ | delete + `StorageUnavailable` |
| Concurrent uploads cannot collide | ✅ | id in the key; 12-way test |
| Both nodes see the same documents | ✅ | `list_metadata` from shared storage; cross-node test |
| Private bucket, presigned access only | ✅ | no ACL call; `generate_presigned_url` |
| S3 mode never proxies bytes | ✅ | `/content` returns 403 in S3 mode + test |
| No credential argument to boto3 | ✅ | `_client_kwargs` contains only region and optional endpoint |

### 3.3 Security

| Check | Result | Evidence |
|---|---|---|
| No access keys in the repository | ✅ | grep for `AKIA…`/`aws_secret` returns nothing |
| `/internal/*` authenticated | ✅ | constant-time `hmac.compare_digest`; 401 tests |
| Optional source restriction | ✅ | `INTERNAL_ALLOWED_CIDRS` |
| Operator routes require a separate token | ✅ | `admin_only`; 401 test |
| Internal + admin blocked at the edge | ✅ | `nginx.conf` `deny all; return 403` |
| Path traversal neutralised | ✅ | `../../etc/passwd` → `passwd`; key never escapes |
| Symlink/escape protection on the local mirror | ✅ | `_path` verifies the resolved path stays under the root |
| Unencrypted PUT denied | ✅ | IAM `Deny` on missing `x-amz-server-side-encryption` |
| Non-TLS denied | ✅ | IAM `Deny` on `aws:SecureTransport=false` |
| Production refuses weak config | ✅ | `Settings.validate` + `create_app` `RuntimeError` |

### 3.4 Interface integrity

| Check | Result | Evidence |
|---|---|---|
| No hardcoded statistics | ✅ | every card filled from `/api/stats` |
| No dead buttons | ✅ | upload, verify, copy, download, delete, seed, force-election all call a route |
| Unfinished affordances | none — every visible control is wired | — |
| Empty states handled | ✅ | documents table, activity feed, peer table, log |
| Errors surfaced to the user | ✅ | toast + inline banner with the server's `message` |
| Responsive | ✅ | breakpoints at 1180/860/560 px; drawer under 860 px |
| Accessible basics | ✅ | skip link, `aria-label` on icon buttons, focus-visible ring, semantic tables |
| No CDN dependency | ✅ | all CSS/JS local, favicon is inline SVG |

## 4. Known limitations (stated, not hidden)

1. **Two-node split brain.** No majority exists. The term guard bounds the window to
   one round trip; a third node would eliminate it.
2. **Host-level failure.** Two containers on one instance stop together. Documented
   in `docs/ARCHITECTURE.md` §8 and README §18.
3. **No authentication on public routes.** Out of the brief's scope; adding it would
   obscure the graded distributed behaviour. `/internal/*` and operator routes *are*
   protected.
4. **MIME checking is consistency, not content inspection.** A file with a valid
   extension and a matching declared type is accepted; there is no antivirus scan.
5. **Mocked S3 in unit tests.** Proves the boto3 call path, not a live bucket.
   `scripts/verify_upload_s3.py` is the live proof.
6. **Docker, Nginx and EC2 steps are not executed here.** Scripts and procedures are
   complete; execution needs your environment.

## 5. Deliverable checklist

| Deliverable | Status |
|---|---|
| Complete source code (modular, no mega-files) | ✅ |
| Flask app with Application Factory + blueprints | ✅ |
| `POST /upload` returning a presigned link | ✅ |
| Real boto3/S3 service with verification | ✅ |
| Private bucket + IAM least privilege + trust policy | ✅ |
| Dockerfile (non-root, health check) | ✅ |
| docker-compose with two independent nodes + optional Nginx | ✅ |
| Bully algorithm over real HTTP | ✅ |
| Heartbeat supervisor + automatic failover | ✅ |
| Multithreading + concurrency tests | ✅ |
| Validation module with correct status codes | ✅ |
| Professional responsive UI (6 pages, design system) | ✅ |
| Pytest suite (102 tests) | ✅ |
| Verification scripts (cluster, S3, Nginx, deployment, concurrency) | ✅ |
| AWS provisioning + bootstrap scripts | ✅ |
| README, API, Architecture, Deployment docs | ✅ |
| DEMO_GUIDE (20 tests) | ✅ |
| ORAL_QA (all topics + individual questions) | ✅ |
| CLEANUP (destructive steps confirmed explicitly) | ✅ |
| COMPLIANCE matrix | ✅ |

## 6. Verdict

The repository satisfies every requirement of the IT332 brief in code, configuration
or documented procedure, and the parts that can be executed without an AWS account or
a Docker daemon are verified by 102 passing tests. The remaining verification is
deliberately delegated to `scripts/verify_cluster.py`, `scripts/verify_upload_s3.py`
and `scripts/verify_nginx.py`, which produce their own evidence on the exam machine.

Present the project with that distinction intact: executed tests prove the logic,
the verification scripts prove the cloud and container behaviour, and the compliance
matrix states exactly which is which.