# Oral Examination — Questions and Answers

Answer style that scores well: define the term, say where it lives in *this*
project, then state the limit. Examiners reward the limit, because it proves you
understand rather than memorised.

---

## A. Distributed systems

**What is a distributed system?**
A set of independent computers that appear to their users as one coherent system.
The defining property is that components communicate only by passing messages over
a network, so they can fail independently. Here: two containers, one HTTP API, one
shared bucket. Neither container can read the other's memory.

**What is leader election?**
A protocol that makes the nodes agree on exactly one coordinator, so decisions that
must be serialised have a single owner. In CloudStore the coordinator owns the
heartbeat stream and the authoritative term. The election must be deterministic and
must converge after a failure.

**What is the Bully Algorithm?**
A election algorithm based on unique priorities. A node that notices the coordinator
is gone sends ELECTION to every node with a higher priority. Whoever answers OK
takes over the contest; a node that receives no OK is the highest live member and
announces itself as COORDINATOR. The name comes from the strongest node "bullying"
the weaker ones out of the contest.

In this project: node 1 = priority 10, node 2 = priority 20.
`app/distributed/bully.py` implements `run_election`, `handle_election`,
`handle_coordinator`.

**Why priorities rather than "first come"?**
Because it gives a deterministic winner. With priorities, the outcome after any
partition is predictable, and the highest node always resumes leadership once it
returns. Random or first-come election can flap.

**What is a heartbeat?**
A periodic "I am alive" message. The leader posts `/internal/heartbeat` every 2 s.
A follower that has not received one within the failure timeout concludes the
leader may be dead. Heartbeats are cheap liveness evidence, not proof: they can be
delayed by the network, which is why this implementation probes the peer before
acting.

**What is fault tolerance?**
The ability of a system to keep providing service when a component fails. In
CloudStore the failing component is a container. Detection (heartbeat) plus recovery
(election) together provide it. Note what is *not* covered: if the EC2 instance dies,
both containers die. That needs a second instance in another Availability Zone.

**What is partial failure?**
One component fails while others keep working, and the failure is not total or
obvious. Classic example: the web process is healthy but S3 is unreachable.
CloudStore reports the two states separately — `/api/health` returns 200 (the
process is alive) while `/api/ready` returns 503 with `storage.reason`
(`connectivity`, `no_credentials`, `access_denied`, `bucket_missing`). Uploads fail
with 503 and a specific reason instead of a generic 500, so the operator knows what
to fix.

**What is split brain?**
Two nodes both believe they are the leader and both accept writes or issue
conflicting decisions. It happens when a network partition prevents agreement and
there is no majority to arbitrate. With two nodes there is no majority: 1 of 2 is
not a quorum.

**How is split brain handled here?**
It is *bounded*, not eliminated, and I say so honestly. Two guards:
1. Monotonic terms — a node rejects any COORDINATOR or heartbeat whose term is lower
   than its own.
2. On an equal term, the higher `(priority, node_id)` pair wins, and a live leader
   re-asserts its term rather than yielding to a stale challenge.

So even if both briefly claim leadership, the next round trip resolves it in favour
of the stronger node. A third node would remove the window entirely, because 2 of 3
is a majority.

**Why are two independent containers required?**
Because the requirement is to demonstrate failure tolerance. Two threads in one
process share memory and die together; stopping one would be meaningless. Two
containers have separate PIDs, separate network namespaces and separate in-memory
state, so `docker stop` genuinely kills a node. Communication between them is real
HTTP over the Docker bridge network — the same protocol a real distributed system
uses.

**What happens when the leader stops?**
1. Heartbeats stop arriving.
2. After 6 s of silence the follower probes `GET /api/node/status` on the peer.
3. The probe fails, so it logs `HEARTBEAT_TIMEOUT` and starts an election.
4. It sends ELECTION to higher-priority peers; the only one is dead, so no OK.
5. It becomes leader at `term + 1` and announces COORDINATOR (0 peers reachable).
6. It continues serving every request; uploads still target the same bucket.

**How does the surviving node become leader?**
By the Bully rule: no higher-priority node answered OK, therefore it is the highest
live member, therefore it claims the term. The new term is strictly greater than
the one it observed, so a returning node cannot resurrect the old authority.

**What happens when the failed node returns?**
On boot it does **not** start a contest blindly. It calls `sync_with_peers`, adopts
the current term and leader, then compares priorities. Node 2 (20) outranks node 1
(10), so it starts a takeover election in a *new* term. Node 1 accepts because the
term is newer. This is "recovery", and it is the last requirement of the demo.

**Why does the follower still serve requests?**
Because leader election and availability are separate concerns. The leader is the
coordinator for cluster decisions; every replica can read and write the shared
bucket. Treating the follower as a hot standby would halve capacity for no reason —
and would confuse the examiner's question about load balancing.

---

## B. AWS

**What is EC2?**
Elastic Compute Cloud: resizable virtual servers. You choose an AMI, an instance
type, a network and a security group, and you get a machine you administer. Here it
runs Ubuntu with Docker.

**What is S3?**
Simple Storage Service: object storage. You store arbitrary bytes as objects inside
buckets, addressed by key. It is not a file system and not a database: no partial
writes, no in-place edit, no rename. It is designed for durability and scale, and
access is over HTTP.

**Difference between EC2 and S3?**
EC2 is compute — a running machine with an OS, CPU, RAM and a local disk that
disappears with the instance. S3 is storage — durable objects reached over HTTP that
survive instance termination. EC2 is where the code runs; S3 is where the files
live. That is why both containers can share the archive: they share S3, not a disk.

**What is IAM?**
Identity and Access Management: the AWS service that defines *who* may do *what* on
*which resources*. It has users, groups, roles and policies. Policies are JSON
documents with Effect, Action, Resource and optional Condition.

**What is an IAM Role?**
An identity that is assumed temporarily rather than owned by a person. Nobody holds
its password. AWS issues short-lived credentials (typically under an hour) and
rotates them. For EC2, the role is assumed by the instance itself.

**What is an Instance Profile?**
The container that attaches a role to an EC2 instance. A role cannot be attached
directly; you put it in an instance profile and attach the profile. Without it, the
instance has no role and boto3 finds no credentials.

**Why should access keys not be in source code?**
Because a key in source is a permanent credential that leaks everywhere the code
goes: git history, Docker layers, screenshots, CI logs, a shared zip. It cannot be
scoped to a machine and it does not expire. Rotating it means editing and
redeploying. A role gives time-limited credentials, scoped to the policy, with no
secret in the repository or the image at all.

**How does boto3 obtain credentials?**
Through its default provider chain. In order: explicit arguments (never used here),
environment variables, shared config/credentials files, then the instance metadata
service (IMDSv2) which returns the role's temporary credentials. On EC2 with an
instance profile, the last step is what happens — which is why `aws sts
get-caller-identity` shows an `assumed-role` ARN.

**What is a presigned URL?**
A URL that grants temporary access to a private object. The credentials sign the
request parameters (bucket, key, expiry) and the signature appears in the query
string, so a browser can fetch the object without any AWS credential. It expires —
900 s here — and can be scoped, e.g. to force a download filename. It is a bearer
token: whoever holds it can read that object until it expires.

**Why is the bucket private?**
Because a public bucket means anyone with a URL can read or enumerate your data, and
public buckets are the most common cause of S3 data leaks. Private + presigned URLs
gives controlled, auditable, expiring access. The policy here also enables
block-public-access and denies any `PutObject` without AES256.

**What does the IAM policy actually grant?**
`ListBucket` and `GetBucketLocation` on the bucket; `PutObject`, `GetObject`,
`DeleteObject` only under `documents/*` and `meta/*`; `sts:GetCallerIdentity` for the
health probe. Plus two explicit denies: unencrypted PUTs, and non-TLS requests.

**Where is the region configured, and why does it matter?**
`S3_REGION` in `.env`. boto3 must sign requests for the bucket's region; a mismatch
produces `AuthorizationHeaderMalformed` or redirect errors. `us-east-1` is the
default here.

---

## C. Docker

**What is Docker?**
A platform for packaging an application with its dependencies into an image and
running it as an isolated process (a container) on a shared kernel.

**What is a Dockerfile?**
The build recipe: base image, dependencies, copied source, user, command, health
check. Ours uses `python:3.12-slim`, installs requirements, creates an unprivileged
user (uid 10001), and starts Gunicorn.

**What is Docker Compose?**
A tool for declaring several containers, their networks, volumes, ports and
environment in one YAML file, and starting them as a group. It turns a multi-step
`docker run` sequence into `docker compose up`.

**What is port mapping?**
`-p 8000:5000` (or `"8000:5000"` in compose) publishes host port 8000 to container
port 5000. The container's process listens on 5000 inside its own network namespace;
Docker's proxy forwards traffic arriving at the host's 8000. Both nodes listen on
5000 internally and are distinguished only by the host port — which is why the same
image can run twice.

**Difference between a container and an image?**
An image is an immutable filesystem snapshot plus metadata. A container is a running
(or stopped) instance of an image with its own writable layer, PID namespace and
network namespace. One image, two containers here.

**Why two containers?**
To make failure real. A container is a failure domain: stopping it kills the process
and its memory. That is what allows the assignment's requirement — "if the master
stops, control moves automatically to the other" — to be demonstrated truthfully.

**Why one Gunicorn worker?**
Election state is process-local. Two workers in one container would each hold their
own view of `role`, `term` and `leader_id`, and would disagree. Concurrency is
achieved with 16 threads instead, and horizontal scale comes from having more
*containers*, each with its own identity.

**What is the Docker bridge network for?**
It gives each container its own IP and a DNS name (`cloudstore-node1`,
`cloudstore-node2`) reachable by the others but not from the internet. That is how
`PEERS=http://cloudstore-node2:5000` resolves, and why `/internal/*` can stay private.

**Why a health check?**
`HEALTHCHECK` calls `/api/health` inside the container. Docker marks the container
`healthy` only when the process actually answers, which is what `depends_on:
condition: service_healthy` waits for on node 2. It also makes `docker compose ps`
diagnostic.

---

## D. Flask

**What is Flask?**
A minimal WSGI micro-framework: routing, request/response objects, Jinja templates,
blueprints. No ORM or admin generator by default, which suits a course project
where every line should be explainable.

**What is an API endpoint?**
A URL plus HTTP method that performs an operation and returns a representation —
usually JSON here. `POST /upload` is the mandatory endpoint.

**How does `POST /upload` work?**
1. `request.files['file']` — 400 `missing_file` if absent.
2. Measure the body from the stream, never from `Content-Length`.
3. Validate: non-empty, within `MAX_UPLOAD_MB`, safe filename, allowed extension,
   MIME consistent with the extension.
4. `upload_fileobj` to `documents/<id>/<name>` with `ServerSideEncryption=AES256`.
5. `head_object` and compare the stored size; roll back on mismatch.
6. Write `meta/<id>.json`.
7. Generate a presigned URL.
8. Return 200 with the document record and the link.

**What is the Application Factory?**
A `create_app()` function that builds and configures the app and returns it, instead
of a module-level global. Benefits: several apps in one process (tests do this),
configuration injected per environment, and detectable misconfiguration at boot.
Ours refuses to start in production with placeholder secrets.

**What is Gunicorn?**
A production WSGI server that runs Python web apps. It manages worker processes and
threads. It is not a development server: it has no debugger and no auto-reload, and
it handles process supervision.

**What is multithreading?**
Running several threads inside one process, sharing memory, each handling a request.
Useful for I/O-bound work like S3 calls, where a thread spends most of its time
waiting. The cost is shared state — which is why `NodeState` uses a single
re-entrant lock.

**Why not `debug=True` on EC2?**
Because the debugger exposes a remote code execution console and the reloader spawns
a second process that would confuse cluster membership.

---

## E. S3 and security

**How are files uploaded?**
Streamed, never fully buffered in RAM: `upload_fileobj` reads the multipart stream
in chunks and sends it over HTTPS. A 25 MB limit bounds memory use per request.

**How are extensions validated?**
An allow-list (`Config.ALLOWED_EXTENSIONS`) checked against the lowercased suffix of
the sanitised name. Rejected with 415 on the UI endpoint, 400 on `/upload`, and
`code: unsupported_file_type`.

**What about MIME types?**
The declared `Content-Type` is compared with the extension's accepted set. A browser
can lie, so this is consistency checking, not content inspection — real malware
scanning would need a separate step and is out of scope.

**How is maximum size enforced?**
Two layers: Flask's `MAX_CONTENT_LENGTH` rejects the request body early, and the
validator checks the measured byte count. The limit comes from
`MAX_UPLOAD_MB=25`, so it is configuration, not a code constant.

**How are filenames sanitised?**
Path separators are removed (so `../../etc/passwd` becomes `passwd`), control
characters are stripped, illegal characters are replaced with `_`, whitespace is
collapsed, and the length is capped at 120 characters. Unicode such as Arabic is
preserved so a user's file keeps its readable name.

**How are files protected?**
Private bucket, block-public-access, AES256 at rest, TLS in transit enforced by a
policy deny, presigned GETs only, and object keys under scoped prefixes. The
application never serves bytes in S3 mode — `/api/documents/<id>/content` returns
403 and tells the caller to use the presigned URL.

**Why is the bucket private?**
Public objects are readable by anyone with the URL and public buckets are routinely
enumerated. Private + short-lived signed URLs means access is deliberate, scoped and
expiring.

**Where does metadata live, and why not a database?**
In `meta/<id>.json` in the same bucket. The assignment forbids making a database
mandatory, and S3 is sufficient: it is durable, shared by both containers, and
already the store of record for the objects. A local dict would make node 2 appear to
have lost every file uploaded through node 1.

**How is an upload verified?**
`head_object` re-reads what was stored and compares `ContentLength` with the uploaded
size. Only then is metadata written and 200 returned. `/api/documents/<id>/verify`
performs that same read again later, as independent evidence.

---

## F. Nginx

**What is a reverse proxy?**
A server that receives client requests and forwards them to backend servers,
returning their responses. The client talks only to the proxy. Benefits: a single
entry point, TLS termination, retries, and hiding internal topology.

**What is load balancing?**
Distributing incoming requests across several backend instances so none is
overloaded and the service survives one instance failing.

**What is least_conn?**
A balancing strategy that selects the backend with the fewest active connections.
It adapts to real load better than round-robin when request durations vary — and
uploads do vary a lot.

**Difference between load balancing and leader election?**
Load balancing decides *which replica handles this request*; it is about throughput
and availability. Leader election decides *which node is the coordinator*; it is
about agreement on cluster-wide decisions. In this project both nodes handle
requests (balancer), while only one owns the heartbeat/term authority (election).
Conflating them is the most common conceptual mistake in this assignment.

**What does Nginx protect here?**
It denies `/internal/*` and `/api/admin/*` at the edge, so the cluster protocol is
never publicly reachable even though the containers listen on the same bridge.
`proxy_next_upstream` retries the other node when one dies mid-request.

**Why is the bonus implemented separately via a profile?**
So the graded core runs with exactly two containers, and the bonus can be started
explicitly (`--profile lb`) and demonstrated on its own. It also keeps the failure
demo clean: the balancer would otherwise hide which node died.

---

## Individual examination questions

Students should prepare all three sets, because the examiner may ask anything.

### Student 1 — Flask backend and file management

1. Walk me through `POST /upload` line by line. Where exactly do you return 400, and
   why is 413 not used there?
2. Why does the official endpoint return 400 for an oversized file while
   `/api/upload` returns 413? Defend both choices.
3. Show me where a path-traversal filename is neutralised. What would have happened
   without it?
4. Where is the upload size limit enforced, and what are the two layers?
5. Why is metadata written after `head_object` rather than before?
6. What does the Application Factory give you that a global `app` would not?
7. How does `/api/documents` filter, and why does filtering happen server-side?
8. What happens if presigning fails after a successful upload? Why not return an
   error?
9. Show a test that proves concurrent uploads cannot overwrite each other.
10. Which status code would you return for an unsupported type, and why 415 rather
    than 400 on the UI endpoint?

### Student 2 — AWS and cloud infrastructure

1. Draw the path from browser to object in the bucket, naming every hop.
2. Show the two IAM documents. What does each statement allow, and why is the bucket
   ARN different from the object ARN?
3. How does boto3 get credentials on the instance? Name the provider chain steps.
4. Prove no access key exists in the image. (`docker run --rm cloudstore:latest env`
   and a grep over the build context.)
5. Explain `8000:5000`. What breaks if you map `5000:5000` twice?
6. What does the Security Group allow, and why is 5000 not opened on the host?
7. Why must the bucket be private, and how does the user still download a file?
8. What happens if the policy's resource ARN has the wrong bucket name? Which HTTP
   status and which `reason` do you see?
9. Why one worker and 16 threads instead of 4 workers?
10. What would you change to survive the loss of the whole EC2 instance?

### Student 3 — Distributed systems and frontend

1. Explain the Bully algorithm using your own priorities.
2. Which frames are exchanged during a takeover, and what does each carry?
3. Why does a live leader re-assert its term instead of yielding to a challenge?
4. What is a stale frame, and where exactly is it rejected?
5. How does the follower distinguish "leader died" from "one packet was lost"?
6. What is split brain, and how much of it does your design remove? Be precise about
   the remainder.
7. Why is the term monotonic, and what would break if it were not?
8. Which parts of the dashboard would still show data if S3 were down? Explain.
9. Prove that both containers see the same documents, and explain the mechanism.
10. Load balancing versus leader election — one sentence each, then the difference.

### Cross-examination (any student)

* "Node 2 is stopped and node 1 does not take over. Debug it." — expected path:
  `docker ps` → `/api/cluster/status` → `heartbeat_age` vs `FAILURE_TIMEOUT` →
  `remote_addr` allow-list → `docker logs node1` for `ELECTION -> … failed`.
* "An upload returns 503 but the site works. Diagnose." — `/api/ready`,
  `storage.reason`, then decide between role, policy and region.
* "Show me evidence the file is really in S3, not just in the app's memory." — CLI
  `head-object` plus `/verify`, then explain why the second read is independent.