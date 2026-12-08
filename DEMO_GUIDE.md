# Live Demonstration Script

20 tests. Each has a purpose, the exact command, the expected result and what to
say. Rehearse it end to end once; the timings below are real.

**Before you start**

```bash
cd ~/CloudStore
docker compose ps                       # both Up (healthy)
python3 scripts/verify_cluster.py       # all PASS
export A=http://localhost:8000
export B=http://localhost:8001
export TOKEN=$(grep '^ADMIN_TOKEN=' .env | cut -d= -f2-)
```

Open two terminals: one for commands, one for `docker compose logs -f`.

---

## TEST 1 — Start the application

**Purpose:** prove two independent containers are running from one image.

```bash
docker compose up -d --build
docker compose ps
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}\t{{.Status}}'
```

**Expected**

```
NAME               IMAGE              PORTS                      STATUS
cloudstore-node1   cloudstore:latest  0.0.0.0:8000->5000/tcp     Up (healthy)
cloudstore-node2   cloudstore:latest  0.0.0.0:8001->5000/tcp     Up (healthy)
```

**Explain:** one image, two containers, two identities. `8000->5000` is host port
to container port — both processes listen on 5000 inside their own network
namespace. Separate containers, not two threads in one process, because leader
election must survive a process death.

---

## TEST 2 — Open the dashboard

**Purpose:** show that every figure is computed, not hardcoded.

```bash
curl -s $A/api/stats | python3 -m json.tool | head -30
```

Then open `http://<public-ip>:8000/` in the browser.

**Expected:** document count, storage used, cluster members, leading node. On the
page: cluster tiles showing node 2 as coordinator, storage health "Connected",
category bars matching the `summary.categories` object.

**Explain:** the cards are filled by `GET /api/stats`; `summary` is computed by
listing `meta/*.json` in the bucket. Nothing on the page is a literal number.

---

## TEST 3 — Upload a valid file

**Purpose:** the mandatory `POST /upload` path.

```bash
printf 'CloudStore demonstration\n' > demo-report.txt
curl -i -F "file=@demo-report.txt" -F "category=Reports" $A/upload
```

**Expected:** `HTTP/1.1 200`, and a body containing `"success": true`,
`"url": "https://…X-Amz-Signature=…"`, `"document": { "id": "doc_…", "object_key":
"documents/doc_…/demo-report.txt", "storage": "s3", "uploaded_by_node": "2" }`.

**Explain:** the response arrives only after `head_object` confirmed the stored
byte count. Then the presigned URL is minted; if presigning failed the upload would
still be reported as stored (`url_available: false`) so the user never duplicates it.

Note `uploaded_by_node: 2` — the request went to node 1 but the balancer-free
frontend may have been served by either; the field records which container wrote
the record.

---

## TEST 4 — Verify the file inside the real S3 bucket

**Purpose:** the examiner's evidence.

```bash
aws s3 ls s3://cloudstore-yourname-2026/documents/ --recursive
aws s3api head-object --bucket cloudstore-yourname-2026 \
  --key "documents/doc_XXXX/demo-report.txt"
```

Also, the second independent read from the app side:

```bash
curl -s $A/api/documents/doc_XXXX/verify | python3 -m json.tool
```

**Expected:** the object listed by the CLI, `ContentLength: 27`,
`ServerSideEncryption: AES256`, and `"size_matches": true` from the API.

**Explain:** three separate reads of the same fact — upload response, AWS CLI, and
`head_object` through a different endpoint. That is why the claim "it is really in
S3" is verifiable rather than asserted.

---

## TEST 5 — Display the presigned URL

**Purpose:** temporary, signed access to a private object.

```bash
curl -s "$A/api/documents/doc_XXXX/link?disposition=attachment" | python3 -m json.tool
```

**Expected:** `url`, `expires_in_seconds: 900`, `disposition: "attachment"`.

```bash
# The URL works without any AWS credential:
curl -s -o /tmp/downloaded.txt -w '%{http_code}\n' "<paste the url>"
cat /tmp/downloaded.txt
```

**Explain:** the bucket is private; there is no public object ACL. The URL carries
a signature and an expiry, so it grants exactly one read operation for 15 minutes.
Nothing is cached server-side, so every request mints a new link.

---

## TEST 6 — Open the documents page

```bash
curl -s "$A/api/documents?q=demo" | python3 -m json.tool
```

Browser: `http://<ip>:8000/documents`, then type `demo` in the search box and pick
`Reports` in the category filter.

**Expected:** one row; the caption reads "Showing 1 stored document…"; the URL
becomes `/api/documents?q=demo&category=Reports` in the network tab.

**Explain:** filtering happens in the service layer over metadata read from S3, not
in the browser over a cached array — so a document uploaded by the other node is
included.

---

## TEST 7 — Download a document

```bash
curl -s $A/api/documents/doc_XXXX | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["document"]["download_url"])' > /tmp/url.txt
curl -s -o /tmp/file.txt -w 'HTTP %{http_code}  %{size_download} bytes\n' "$(cat /tmp/url.txt)"
diff /tmp/file.txt demo-report.txt && echo "byte-identical"
```

**Expected:** `HTTP 200`, same byte count, `byte-identical`.

**Explain:** the download goes browser → S3 directly, not through Flask. The
application never proxies file bytes in S3 mode, which keeps the container small
and the bucket private.

---

## TEST 8 — Show both running containers

```bash
docker ps --filter name=cloudstore
docker inspect --format '{{.Name}} image={{.Config.Image}} env={{range .Config.Env}}{{if or (eq . "NODE_ID=1") (eq . "NODE_ID=2")}}{{.}} {{end}}{{end}}' $(docker ps -q --filter name=cloudstore)
```

**Expected:** two rows, same image, `NODE_ID=1` and `NODE_ID=2` respectively.

**Explain:** this is the requirement "two independent copies of the application".
Not a simulation: two PIDs, two network namespaces, two Gunicorn masters.

---

## TEST 9 — Display the current leader

```bash
curl -s $A/api/leader | python3 -m json.tool
curl -s $B/api/leader | python3 -m json.tool
curl -s $A/api/cluster/status | python3 -m json.tool
```

**Expected:** both nodes report `"leader_id": "2"`, the same `term`, and node 2 has
`"is_local_node": true`.

**Explain:** priorities are 10 and 20, so node 2 wins. Both nodes agree because
they exchange COORDINATOR frames; agreement is not assumed.

---

## TEST 10 — Stop the current leader

```bash
docker stop cloudstore-node2
docker ps --filter name=cloudstore
```

**Expected:** only `cloudstore-node1` remains. The dashboard at `:8000` now shows
node 2 as "unreachable" within a few seconds.

**Explain:** killing the container is the only honest way to demonstrate failover.
A dashboard toggle would prove nothing; here the process is genuinely gone, so no
heartbeat can arrive.

---

## TEST 11 — Show heartbeat failure detection

```bash
for i in 1 2 3 4 5 6 7 8; do
  printf 't+%ss  ' "$((i*2))"
  curl -s $A/api/cluster/status | python3 -c \
    'import json,sys; d=json.load(sys.stdin); print("state=%s heartbeat_age=%.1fs alive=%s/%s" % (d["election_state"], d["heartbeat_age_seconds"], d["alive_members"], d["total_members"]))'
  sleep 2
done
```

**Expected:** ages climb past 6 s, `alive_members` drops to 1, and the state moves
from `stable` to `electing` and back to `stable`.

Then the log evidence:

```bash
docker compose logs node1 | tail -20
curl -s "$A/api/messages?limit=15" | python3 -m json.tool | head -40
```

**Expected frames:** `HEARTBEAT -> … failed`, `HEARTBEAT_TIMEOUT` with "no
heartbeat for 6.x s", then `ELECTION`.

**Explain:** the follower does not accuse on the clock alone. It calls
`GET /api/node/status` on the peer first; only when that also fails does it declare
the leader dead. That is how a single dropped packet is prevented from causing a
false election.

---

## TEST 12 — Show the automatic Bully election

```bash
sleep 10
curl -s $A/api/leader | python3 -m json.tool
curl -s "$A/api/messages?limit=10" | python3 -m json.tool
docker compose logs node1 | grep -E "Election|coordinator|COORDINATOR"
```

**Expected:** `"leader_id": "1"`, `"is_local_node": true`, and a term higher than
before. Frames: `ELECTION` from node 1, a failed `ELECTION -> http://cloudstore-node2:5000`,
then `COORDINATOR announced to 0 peer(s)`.

**Explain:** node 1 sends ELECTION upward; the only higher peer is unreachable, so
no OK comes back. By Bully's rule the node that receives no OK is the highest live
member and claims the term. The new term is strictly greater, which is what
prevents a returning node from resurrecting stale authority.

---

## TEST 13 — Verify the survivor keeps serving

```bash
curl -s -o /dev/null -w 'health HTTP %{http_code}\n' $A/api/health
curl -s -o /dev/null -w 'ready  HTTP %{http_code}\n' $A/api/ready
printf 'survivor upload\n' > after-failover.txt
curl -s -F "file=@after-failover.txt" $A/upload | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print("upload success:", d["success"], "by node", d["document"]["uploaded_by_node"])'
curl -s $A/api/documents | python3 -c 'import json,sys; print("documents:", json.load(sys.stdin)["count"])'
```

**Expected:** `200`, `200`, `upload success: True by node 1`, and a document count
one higher than before.

**Explain:** this is the point of the whole exercise. The cluster lost its
coordinator and the application did not stop: election determined a new coordinator
and that node continues to serve. Note that node 1 was already serving uploads as a
follower — leader election chooses the coordinator, it does not gate traffic.

---

## TEST 14 — Restart the failed node

```bash
docker start cloudstore-node2
docker compose ps
sleep 2 && docker compose logs --tail=15 node2
```

**Expected:** node 2 `Up (healthy)`; logs show `Boot sync: node 2 adopts 1 as leader`
followed by a takeover decision.

**Explain:** on boot the node asks its peer for the current term instead of starting
a fresh contest it might win by accident. It adopts term N, then compares
priorities: 20 > 10, so it legitimately takes over.

---

## TEST 15 — Demonstrate leader recovery and re-election

```bash
sleep 12
curl -s $A/api/leader | python3 -m json.tool
curl -s $B/api/leader | python3 -m json.tool
curl -s "$A/api/messages?limit=12" | python3 -m json.tool
```

**Expected:** both report `"leader_id": "2"` in a **higher** term than TEST 12;
frames contain `BOOT_TAKEOVER`, `ELECTION`, `OK`, `COORDINATOR`.

**Explain:** the higher-priority node reclaims leadership without human
intervention, and both nodes converge on the same term. This completes the cycle
required by the assignment: 2 leads → 2 dies → 1 leads → 2 returns → 2 leads.

---

## TEST 16 — Simultaneous uploads

```bash
./scripts/test_concurrency.sh 10
```

**Expected**

```
==> sending 10 concurrent uploads to http://localhost:8000
  accepted  : 10
  unique ids: 10
[PASS] every concurrent upload produced its own document
==> stored documents as reported by the other node
  node 2 sees N documents
```

**Explain:** 16 Gunicorn threads on one worker. Because election state is
process-local, a second worker would hold a conflicting view of the cluster — the
concurrency must come from threads, not workers. Each upload allocates its own
`doc_…` id, so identical filenames cannot collide.

---

## TEST 17 — Invalid file rejection

```bash
printf 'MZ fake binary' > virus.exe
curl -i -F "file=@virus.exe" $A/upload
curl -i -F "file=@virus.exe" $A/api/upload
```

**Expected**

```
HTTP/1.1 400
{"success": false, "error": "validation_failed", "code": "unsupported_file_type",
 "message": "'.exe' files are not allowed. Allowed types: …"}
```

and `HTTP/1.1 415` on the UI endpoint with the same `code`.

**Explain:** the official endpoint answers every invalid request with 400 as the
assignment specifies, but the `code` field still tells you exactly what failed. The
UI endpoint keeps precise REST semantics (415) because that is better for clients
and the test suite.

---

## TEST 18 — Oversized file rejection

```bash
# MAX_UPLOAD_MB is 25 in .env
python3 -c "open('big.bin','wb').write(b'x'*(26*1024*1024))"
curl -i -F "file=@big.bin" $A/upload | head -12
curl -i -F "file=@big.bin" $A/api/upload | head -12
```

**Expected:** `HTTP 400` with `"code": "file_too_large"` on `/upload`, and
`HTTP 413` with the same code on `/api/upload`.

**Explain:** two layers enforce it. Flask's `MAX_CONTENT_LENGTH` rejects the body
before it is buffered in full, and the validator checks the measured size again.
The limit is an environment variable, not a constant in code.

---

## TEST 19 — Demonstrate HTTP 200 and HTTP 400

```bash
printf 'ok' > ok.txt
curl -s -o /dev/null -w 'valid   -> %{http_code}\n' -F "file=@ok.txt" $A/upload
curl -s -o /dev/null -w 'no file -> %{http_code}\n' -X POST $A/upload
: > empty.txt
curl -s -o /dev/null -w 'empty   -> %{http_code}\n' -F "file=@empty.txt" $A/upload
curl -s -o /dev/null -w '404     -> %{http_code}\n' $A/api/documents/doc_000000000000
curl -s -o /dev/null -w '401     -> %{http_code}\n' -X POST $A/internal/heartbeat \
  -H 'Content-Type: application/json' -d '{"term":1,"leader_id":"2","priority":20}'
```

**Expected**

```
valid   -> 200
no file -> 400
empty   -> 400
404     -> 404
401     -> 401
```

**Explain:** status codes are part of the contract and are covered by tests
(`tests/test_upload.py`). A 200 is only returned after storage verification.

---

## TEST 20 — Nginx load balancing (bonus)

```bash
docker compose --profile lb up -d
python3 scripts/verify_nginx.py --requests 12
for i in $(seq 1 6); do curl -s -o /dev/null -D - http://localhost/api/health | grep -i x-served-by; done
```

**Expected**

```
[PASS] nginx answers on http://localhost:80
  request 01 -> node 1 (priority 10)
  request 02 -> node 2 (priority 20)
  …
[PASS] requests were distributed across both containers
[PASS] /internal/* is refused at the public entry point (403)
[PASS] /api/admin/* is refused at the public entry point (403)
```

**Explain:** `least_conn` sends the next request to whichever node has fewer active
connections. `X-Served-By` proves which container answered. And crucially: **load
balancing is not leader election.** The balancer distributes traffic; the election
chooses the coordinator. Node 1 serves requests normally while being the follower —
it is a replica, not a hot standby. Nginx also blocks `/internal/*` at the edge, so
the cluster protocol is never publicly reachable.

---

## Closing summary (2 minutes)

1. Files go to a **private, encrypted S3 bucket** through boto3 with **no keys in
   the code** — the EC2 instance role supplies rotating credentials.
2. Metadata lives in the same bucket, so the two containers are true replicas of
   one archive.
3. The **Bully algorithm** runs over real HTTP between two independent processes:
   priority 20 leads, and when it dies, priority 10 detects the silence, elects
   itself and keeps serving.
4. When the strong node returns, it reclaims leadership in a higher term, which is
   why stale messages cannot corrupt the cluster.
5. The deployment is honest about its limits: two containers on one EC2 instance
   tolerate container failure, not host failure, and two nodes cannot form a
   majority, so split brain is bounded by the term guard rather than eliminated.

## If a step fails during the demo

| Step | Recovery |
|---|---|
| TEST 3 returns 503 | `curl -s $A/api/ready` → read `storage.reason`; check the instance profile |
| TEST 11 shows no timeout | the container took longer than 6 s to die; wait and re-read |
| TEST 12 leader stays 2 | node 2 did not actually stop: `docker ps` |
| TEST 15 node 2 does not lead | wait 12 s; check `api/messages` for `BOOT_TAKEOVER` |
| TEST 16 duplicate ids | impossible unless the image is stale: `docker compose build --no-cache` |
| TEST 20 all one node | `least_conn` with keep-alive can skew; use `--requests 20` |