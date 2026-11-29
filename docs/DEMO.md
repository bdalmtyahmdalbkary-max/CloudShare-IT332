# Live demonstration script

Timed for a 10–12 minute slot. Say the *why* after each action, not before.

## Setup (before the session)

```bash
cd cloudshare && ./scripts/start.sh
docker compose ps
```

Both containers should say `healthy`. Have two terminals ready: one for `docker`, one for `curl`.

## Minute 0–1 · Frame the system

> "Two Flask containers on one Ubuntu host. They share a Docker bridge, both write to one private S3
> bucket, and they elect a coordinator with the Bully algorithm. If the coordinator dies, the follower
> notices missed heartbeats and takes over without a button press."

## Minute 1–2 · Show the containers and the mapping

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

Point out `8000->5000` and `8001->5000`, then explain why 5000 is not published: node-to-node traffic
stays on the bridge.

## Minute 2–3 · Show the leader and the priorities it compares

```bash
curl -s localhost:8000/leader | jq
curl -s localhost:8001/leader | jq
curl -s localhost:8000/node/status | jq '.peers'
```

Both must agree on `node2` (priority 20) and the same `term`. Point at the `peers` block and say the
priority shown there is what the Bully comparison actually reads — if it were `null`, the election would
silently pick the wrong node while every endpoint still looked healthy.

## Minute 3–5 · Upload and prove it landed

```bash
curl -i -F "file=@README.md" localhost:8000/upload
```

Read the 201 body aloud: `object_key`, `size_bytes`, `etag`, `verified_in_s3: true`. Then prove it
independently:

```bash
aws s3api head-object --bucket $BUCKET --key <object_key>
```

> "The server called head_object and compared ContentLength before answering 201. A URL alone would not
> have been proof."

## Minute 5–6 · Prove credentials come from the role

```bash
aws sts get-caller-identity
grep -rn "AKIA" . || echo "no access keys in source"
```

The ARN contains `assumed-role/CloudShareEC2S3Role`. Emphasise that nothing was pasted into the code.

## Minute 6–8 · Kill the leader, watch automatic recovery

```bash
docker stop cloudshare-node2
watch -n 1 curl -s localhost:8000/leader
```

Narrate: heartbeat every 2 s, timeout 6 s, so three misses. At ~7 s the term increments and `node1`
becomes leader. No endpoint was called by hand. Press `Ctrl+C`.

## Minute 8–9 · Rejoin

```bash
docker start cloudshare-node2 && sleep 4
curl -s localhost:8001/cluster/status | jq '{leader_id, term, election_state}'
```

`node2` comes back as a follower and adopts the newer term. Restarting a node does not steal leadership
back — the term guard prevents that.

## Minute 9–10 · Concurrency and rejection

```bash
for i in $(seq 1 8); do
  curl -s -o /dev/null -w "%{http_code} " -F "file=@README.md;filename=doc$i.md" localhost:8000/upload
done; echo
curl -i -F "file=@payload.exe" localhost:8000/upload | head -1
```

Expect eight `201`s with distinct keys, then `415`. Mention `413` for oversize.

## Minute 10–11 · Bonus: load balancing

```bash
docker compose --profile bonus up -d
for i in 1 2 3 4; do curl -s -o /dev/null -D - localhost/healthz | grep -i x-served-by; done
```

Both nodes appear. Then state the distinction: the balancer spreads requests; the election chooses one
coordinator. Different problems.

## Minute 11–12 · Close on limitations

Say plainly: shared host means host failure kills the cluster; two nodes have no quorum, so a partition
can split-brain; a timeout is a suspicion, not proof. This honesty is what the oral examination rewards.

## Reset for the next group

```bash
docker start cloudshare-node2 2>/dev/null || true
docker compose --profile bonus down
./scripts/start.sh
```