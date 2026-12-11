# Live demonstration script

Timed for a 10–12 minute slot. Say the *why* after each action, not before.

## Setup (before the session)

```bash
cd cloudshare && ./scripts/start.sh
docker compose ps
```

Both containers should say `healthy`. Keep two windows: the **console** in a browser and a **terminal**
for `docker`/`curl`. Open `http://<your-ip>:8000` — that page is the demonstration surface, because every
claim below becomes visible there instead of scrolling past in a log.

## Minute 0–1 · Frame the system

> "Two Flask containers on one Ubuntu host. They share a Docker bridge, both write to one private S3
> bucket, and they elect a coordinator with the Bully algorithm. If the coordinator dies, the follower
> notices missed heartbeats and takes over without a button press."

Point at the header: node identity, its priority, and the storage chip that says the bucket is reachable.

## Minute 1–2 · Show the containers and the mapping

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

Point out `8000->5000` and `8001->5000`, then explain why 5000 is not published: node-to-node traffic
stays on the bridge. Open both ports in two tabs and show that each page names a different `self` node.

## Minute 2–3 · Show the leader and the priorities it compares

```bash
curl -s localhost:8000/leader | jq
curl -s localhost:8001/leader | jq
curl -s localhost:8000/node/status | jq '.peers'
```

On screen, both tabs must agree on `node2` (priority 20) and the same **term**. Read the peer priority
aloud: that number is what the Bully comparison actually reads. If it were `null`, the election would
silently pick the wrong node while every endpoint still looked healthy.

Click **Force election** and show the term increment and the same coordinator being re-announced. Then say
that the automatic path never uses this button.

## Minute 3–5 · Upload and prove it landed

Drag a file onto the upload card (or `curl -i -F "file=@README.md" localhost:8000/upload`).

Read the result panel aloud: **HTTP 200**, `object_key`, `size_bytes`, `etag`, and
"head_object metadata matched content length". Then prove it independently:

```bash
aws s3api head-object --bucket $BUCKET --key <object_key>
```

> "The server called head_object and compared ContentLength before answering 200. A URL alone would not
> have been proof. The bucket inspector below is a second, independent proof: it lists the object straight
> from S3."

Press **Refresh** on the bucket inspector and point at the same key appearing there.

## Minute 5–6 · Prove credentials come from the role

```bash
aws sts get-caller-identity
grep -rn "AKIA" . || echo "no access keys in source"
```

The ARN contains `assumed-role/CloudShareEC2S3Role`. Emphasise that nothing was pasted into the code —
the storage chip reports `credential_source: instance-role` from the readiness probe.

## Minute 6–8 · Kill the leader, watch automatic recovery

```bash
docker stop cloudshare-node2
```

Keep watching the console and narrate what is on screen: heartbeats every 2 s, timeout 6 s, so three
misses. At ~7 s a `HEARTBEAT_TIMEOUT` frame appears in the protocol log, the term increments, and node1
becomes coordinator. No endpoint was called by hand.

The protocol log is the evidence: `HEARTBEAT_TIMEOUT` → `ELECTION` → `COORDINATOR`.

## Minute 8–9 · Rejoin

```bash
docker start cloudshare-node2 && sleep 4
```

`node2` comes back as a follower and adopts the newer term. Restarting a node does not steal leadership
back — the term guard prevents that. Show both tabs now agreeing on `node1` with the new term.

## Minute 9–10 · Concurrency and rejection

```bash
for i in $(seq 1 8); do
  curl -s -o /dev/null -w "%{http_code} " -F "file=@README.md;filename=doc$i.md" localhost:8000/upload
done; echo
curl -i -F "file=@payload.exe" localhost:8000/upload | head -1
```

Expect eight `200`s with distinct keys, then `400` with `code: unsupported_type`. Mention that an oversize
body and an empty file also return `400`, each with its own `code` (`too_large`, `empty_file`) — the console
shows the same message with the server's own detail text.

## Minute 10–11 · Bonus: load balancing

```bash
docker compose --profile bonus up -d
for i in 1 2 3 4; do curl -s -o /dev/null -D - localhost/healthz | grep -i x-served-by; done
```

Both nodes appear through port 80. Then state the distinction: the balancer spreads requests; the
election chooses one coordinator. Different problems, and they coexist.

## Minute 11–12 · Close on limitations

Say plainly: the shared host means host failure kills the cluster; two nodes have no quorum, so a
partition can split-brain — the console names `split_brain` when it sees two claimants instead of hiding
it; and a heartbeat timeout is a suspicion, not proof. This honesty is what the oral examination rewards.

## Reset for the next group

```bash
docker start cloudshare-node2 2>/dev/null || true
docker compose --profile bonus down
./scripts/start.sh
```

## If AWS is unavailable during the discussion

Run the same console against a local S3-compatible endpoint, and say clearly that only the storage backend
was substituted:

```bash
pip install -r requirements-dev.txt        # includes moto, test-only
python scripts/verify_storage.py           # real PUT, head_object, list, presigned read, 15 checks
```

The console then runs with `S3_ENDPOINT_URL` set (see `README.md` §12.1) and every upload/listing step above
behaves identically, because it is the same boto3 code path.