# CloudStore — Test Report

Real execution record for the repaired project. Every number below comes from a
command run in this environment on 2026-12-10. Anything that could not run is
listed explicitly in §8 rather than reported as a success.

- Environment: Linux, Python **3.10.18**, nginx **1.27.5**, PyYAML 6.0.1
- Docker daemon: **absent** (`docker: command not found`)
- AWS CLI / credentials / AWS network: **absent**
- Test suite: **104 passed, 1 warning, 6.67 s**

---

## 1. Syntax

```
$ python -m compileall -q app run.py scripts tests
COMPILE_OK
```

All Python sources and test modules compile. The two files touched in the repair
round were also compiled individually:

```
$ python -m py_compile app/services/s3_service.py tests/test_s3.py
PY_OK
```

Shell script syntax:

```
$ bash -n scripts/cleanup.sh
SYNTAX_OK
```

Nginx configuration syntax (rendered test copy, see §7):

```
$ nginx -t -c /tmp/nginx-test/nginx.conf -p /tmp/nginx-test
nginx: the configuration file /tmp/nginx-test/nginx.conf syntax is ok
nginx: configuration file /tmp/nginx-test/nginx.conf test is successful
```

---

## 2. Dependency check

```
$ python -m pip check
aiobotocore 2.6.0 has requirement botocore<1.31.18,>=1.31.17, but you have botocore 1.34.144.
pytest-asyncio 1.5.0 has requirement pytest>=8.4, but you have pytest 8.2.2.
streamlit 1.41.1 has requirement rich<14,>=10.14.0, but you have rich 14.2.0.
zhipuai 2.0.1 has requirement pyjwt~=2.8.0, but you have pyjwt 2.15.1.
```

Four conflicts, **all environment-level**. None of these packages appear in
`requirements.txt` or `requirements-dev.txt`; they are pre-installed in the shared
sandbox image. The project's own pins resolve cleanly:

```
Flask==3.0.3
Werkzeug==3.0.3
boto3==1.34.144
botocore==1.34.144
requests==2.32.3
gunicorn==22.0.0
```

`botocore` is pinned to the same version as `boto3`, so the pair is internally
consistent. Inside the container the image installs only these pins, so `pip check`
is expected to be clean there.

---

## 3. Unit and integration tests

```
$ python -m pytest -q
104 passed, 1 warning in 6.67s
```

Distribution by module (collected counts):

| Module | Tests | What it covers |
|---|---|---|
| `test_validation.py` | 21 | filename sanitisation, extension allow-list, size limits, MIME agreement, document-id format, display helpers |
| `test_documents.py` | 18 | list/search/filter, metadata read, presign, delete, 404 handling, cross-node visibility |
| `test_election.py` | 15 | initial election, priority ordering, tie-break, stale-term rejection, live-leader re-assertion, boot takeover, escalation cooldown, stalled-election recovery |
| `test_integration.py` | 13 | end-to-end upload → list → detail → verify → delete, page rendering, error-handler contracts |
| `test_s3.py` | 13 | `moto` round-trip: put/head/list/presign/delete, missing bucket, local-route refusal in S3 mode, production storage guard |
| `test_heartbeat.py` | 11 | heartbeat acceptance, term guards, timeout detection, probe rescue, leader change propagation |
| `test_upload.py` | 9 | `200` contract, missing file, empty file, bad extension, oversized, storage failure mapping |
| `test_concurrency.py` | 4 | parallel uploads, unique ids, no interleaved state corruption |
| **Total** | **104** | |

Two tests were added in this repair round:
`test_production_refuses_local_storage_backend` and
`test_production_validation_lists_local_backend_problem`. Both failed on first run,
which exposed that `Config.is_production()` read a stale settings snapshot; after
correcting it to read `cls.ENVIRONMENT`, the suite went green.

The single warning is emitted by a third-party `requests` import in the sandbox
interpreter (`urllib3`/`chardet` version notice), unrelated to project code.

---

## 4. Application-level tests (live processes)

Two real Flask processes were started (`PORT`-based, distinct node ids, priorities,
ports and storage roots) and exercised over HTTP.

### 4.1 Page rendering

| Path | Status | `cs-icon` occurrences |
|---|---|---|
| `/` | 200 | 18 |
| `/documents` | 200 | 12 |
| `/monitoring` | 200 | 12 |
| `/architecture` | 200 | 11 |

No `UndefinedError` from any page; the Jinja macro layer resolves correctly.

### 4.2 Upload contract

| Case | Endpoint | Expected | Observed |
|---|---|---|---|
| Valid 12-byte `.txt` | `/upload` | 200 | `200`, id/key/size/etag returned |
| No `file` field | `/upload` | 400 | `400 {"code":"missing_file"}` |
| `.exe` file | `/upload` | 400 | `400 {"code":"unsupported_file_type"}` |
| Empty `.pdf` | `/upload` | 400 | `400 {"code":"empty_file"}` |
| 3 MB vs 1 MB limit | `/upload` | 400 | `400 {"code":"file_too_large"}` |
| 3 MB vs 1 MB limit | `/api/upload` | 413 | `413 {"code":"file_too_large"}` |
| 1 KB `.pdf` | `/upload` | 200 | `200` |
| Filename `..evil.txt` | `/upload` | sanitised | stored as `evil.txt`, key `documents/doc_.../evil.txt` |
| Valid, storage unavailable | `/upload` | 503 | `503 {"error":"storage_unavailable","reason":"no_credentials"}` |
| Valid, storage unavailable | `/api/upload` | 503 | `503`, same sanitised body |

The 503 body contains a fixed operational message and a coarse reason code. No ARN,
account id, bucket policy or boto exception text reaches the client.

### 4.3 Concurrency

```
$ seq 1 20 | xargs -P 10 -I{} curl -s -o r{}.json -F "file=@f{}.pdf" .../upload
     20 200
successful: 20  unique ids: 20  sizes preserved: True
```

Twenty simultaneous uploads at 10-way parallelism: all `200`, all ids distinct, every
stored size equal to the uploaded size, and `/api/documents` reported `count=20`.

---

## 5. Distributed tests

Two nodes: `NODE_ID=1 PRIORITY=10` on :8000 and `NODE_ID=2 PRIORITY=20` on :8001,
each listing the other as its only peer with an explicit peer priority.

| Step | Expectation | Observed |
|---|---|---|
| Initial convergence | higher priority wins | node 2 leader, `term 2`, both nodes agree, `stable` |
| Membership integrity | exactly 2 members | `members: [1, 2]`, `alive_members: 2`, `total_members: 2` |
| Heartbeat | fresh, `< 2 s` | `heartbeat_age_seconds: 1.97` |
| Leader failure | survivor takes over | `kill -9` on node 2 → node 1 leader, `term 3`, `stable`, 1/2 alive |
| Node recovery | restarted node reclaims leadership | node 2 → leader, `term 4`, 2/2 members on both nodes |
| Term consistency | both nodes report the same term | `4` on both |
| Coordinator sync | both nodes report the same `leader_id` | `2` on both |

Before the repair, the membership view reported a third phantom member
(`peer-2`, url `"2"`). After mapping internal frames to configured peer URLs, the
table matches the `PEERS` configuration exactly.

---

## 6. Nginx load balancing

The container profile could not run (no Docker daemon), so the bonus was verified
with the real nginx binary in front of the two real node processes — the same
topology the Compose profile creates.

| Check | Command / condition | Result |
|---|---|---|
| Config validity | `nginx -t` on the rendered config | `syntax is ok`, `test is successful` |
| `least_conn` distribution | 20 sequential requests, `X-Served-By` | 11 to node 2 / 9 to node 1, both present |
| Access-log upstreams | `grep upstream=... access.log` | `127.0.0.1:8000 × 6`, `127.0.0.1:8001 × 5` in the first sample |
| Upload through balancer | `curl -F file=@… :8099/upload` | `200`, `served_by: 2`, full document record |
| Internal frame at the edge | `POST :8099/internal/heartbeat` | `403` (denied before proxying) |
| Balancer health endpoint | `GET :8099/nginx-health` | `ok` |
| Single-node failure | kill node 2, 6 requests | `200` × 6, worst latency `2.7 ms` |
| Upload during failure | `curl -F … :8099/upload` | `200`, `served_by: 1`, `5.3 ms` |

Failure handling therefore does not block: `max_fails`/`fail_timeout` plus
`proxy_next_upstream` skip the dead upstream immediately.

Two sandbox-specific adjustments were needed **only for the local test copy** and are
not part of the deliverable config: `user root;` (the sandbox cannot chown its cache
dir) and temp/log paths moved to `/tmp`. The shipped `nginx/nginx.conf` is unchanged.

---

## 7. Docker

Not executable here.

```
$ command -v docker
DOCKER_NOT_INSTALLED
```

| Required command | Status |
|---|---|
| `docker build -t cloudstore:latest .` | NOT RUN — no daemon |
| `docker compose config` | NOT RUN — no Compose plugin |
| `docker compose up -d --build` | NOT RUN |
| `docker compose ps` | NOT RUN |
| `docker compose logs` | NOT RUN |

Substitute verification performed:

- `docker-compose.yml` parsed with PyYAML: services `node1`, `node2`, `nginx`;
  health checks on all three; `nginx` in profile `lb`; **no** `service_healthy`
  edge between the replicas; `nginx` waits only for `service_started`.
- `Dockerfile` asserted by inspection: `python:3.12-slim`, non-root `USER cloudstore`,
  `EXPOSE 5000`, `HEALTHCHECK … /api/health`, Gunicorn `--workers 1 --threads 16`
  bound to `0.0.0.0:5000`.
- The full runtime behaviour the containers provide (two nodes, election, failover,
  balancer) was exercised as real processes in §5 and §6.

---

## 8. AWS verification

Not executable here.

```
$ command -v aws
AWS_CLI_NOT_INSTALLED
```

| Item | Status | Substitute |
|---|---|---|
| `aws sts get-caller-identity` on EC2 | NOT RUN | IAM trust policy inspected: `sts:AssumeRole` limited to `ec2.amazonaws.com` |
| Live `put_object` / `head_object` on a real bucket | NOT RUN | `tests/test_s3.py` exercises the real boto3 call path against `moto` |
| Presigned URL against live S3 | NOT RUN | covered by the `moto` tests and the local-signature route tests |
| Instance-profile resolution through IMDSv2 | NOT RUN | `_client_kwargs()` passes no credentials, so the default chain is the only source |
| Security Group reachability | NOT RUN | inbound rules documented (`22`, `8000`, `8001`, `80`) |
| Missing-bucket behaviour | VERIFIED LIVE | `503 bucket_missing` path proven with a non-existent bucket name |
| Credentials-missing behaviour | VERIFIED LIVE | `503 no_credentials`, sanitised message |

Commands that close these gaps on EC2 are in `REQUIREMENTS_COMPLIANCE.md`
("Remaining manual actions").

---

## 9. Cleanup script tests

| Case | Command | Result |
|---|---|---|
| Syntax | `bash -n scripts/cleanup.sh` | PASS |
| Usage | `./scripts/cleanup.sh --help` | prints the documented flag block, exit 0 |
| Local-only, dry-run | `./scripts/cleanup.sh --dry-run` | stops nothing, states AWS untouched, exit 0 |
| AWS path without CLI | `./scripts/cleanup.sh --aws --dry-run` | explicit "AWS CLI is not installed" message, exit 1 |
| AWS path without bucket | `./scripts/cleanup.sh --aws --dry-run` (bucket unset) | explicit "no bucket given", exit 2 |
| Unknown flag | `./scripts/cleanup.sh --bogus` | `unknown argument`, exit 2 |

The destructive branches (version emptying, bucket deletion, instance termination)
cannot be exercised without AWS credentials; they are guarded by region verification,
instance-tag verification and a typed confirmation, and are printed in full by
`--dry-run`.

---

## 10. Security checks

| Check | Command | Result |
|---|---|---|
| Access-key ids / secret keys / private keys | `rg "AKIA[0-9A-Z]{16}\|aws_secret_access_key\|BEGIN (RSA )?PRIVATE KEY"` | no matches |
| Credential arguments | `rg "aws_access_key_id\|aws_secret_access_key" app scripts` | no matches |
| Debug mode | `rg "debug\s*=\s*True\|app\.run\("` | only `run.py: debug=False` |
| Exposed ports | `rg "0\.0\.0\.0/0" README/docs` | only `8000` and `8001`, in the demo-window guidance |
| `.env` ignored | `git check-ignore -v .env` | `.gitignore:8` |
| Error body leakage | live 503 responses | fixed messages only |
| Internal endpoints at the edge | `POST :8099/internal/heartbeat` | `403` |

---

## 11. Summary

| Area | Runs | Result |
|---|---|---|
| Compile | 1 | PASS |
| Shell syntax | 1 | PASS |
| Nginx syntax | 1 | PASS |
| Pytest | 1 | **104 passed** |
| Live HTTP (pages, uploads, validation) | 10 cases | PASS |
| Concurrency | 20 parallel uploads | PASS |
| Distributed (election, failover, recovery) | 7 checks | PASS |
| Load balancer | 7 checks | PASS |
| Docker build/compose/up/ps | 0 | NOT EXECUTABLE |
| AWS live (S3, IAM, EC2) | 0 | NOT EXECUTABLE |

No test result above is estimated or reconstructed; every PASS maps to a command
whose output is quoted in this report, and every section marked NOT EXECUTABLE names
the environmental reason and the substitute check that was performed instead.