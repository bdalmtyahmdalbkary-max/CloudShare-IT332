# Deployment runbook — CloudShare on AWS EC2

Follow in order. Every step states its verification command; do not mark a step done without observed output.

> **Verification status of this runbook.** It was written and reviewed, not executed: the audit environment
> had no Docker daemon and no AWS credentials. Steps 1–10 are the instructions that convert the `NOT VERIFIED`
> rows in `docs/COMPLIANCE.md` into evidence. Do not claim any of them before you see the expected output.

## 0. Prerequisites

```bash
aws --version            # aws-cli/2.x
docker --version         # 24+
docker compose version   # v2 plugin
```

Set once in the shell that runs the runbook:
`export AWS_REGION=us-east-1`, `export S3_BUCKET=cloudshare-it332-example`.
`cloudshare-it332-example` is a **marked example**; substitute the bucket you actually created, and keep it
identical to `S3_BUCKET` in `.env` and to the bucket rendered into the IAM policy.

## 1. Create the bucket (private)

```bash
aws s3api create-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION"
aws s3api put-public-access-block --bucket "$S3_BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket "$S3_BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

Verify: `aws s3api get-public-access-block --bucket "$S3_BUCKET"` shows all four `true`.

## 2. Create the IAM role and instance profile

```bash
aws iam create-role --role-name CloudShareEC2S3Role \
  --assume-role-policy-document '{
    "Version":"2012-10-17",
    "Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},
                  "Action":"sts:AssumeRole"}]}'

aws iam put-role-policy --role-name CloudShareEC2S3Role \
  --policy-name CloudShareLeastPrivilege \
  --policy-document file://iam/ec2-s3-least-privilege.json

aws iam create-instance-profile --instance-profile-name CloudShareEC2Profile
aws iam add-role-to-instance-profile \
  --instance-profile-name CloudShareEC2Profile --role-name CloudShareEC2S3Role
```

Edit `iam/ec2-s3-least-privilege.json` first and replace **both** occurrences of
`BUCKET_NAME_PLACEHOLDER` with your real bucket name. The policy intentionally ships without a concrete
bucket so the same file cannot silently grant access to a bucket the operator did not choose:

```bash
# fail loudly if the placeholder is still present
grep -q BUCKET_NAME_PLACEHOLDER iam/ec2-s3-least-privilege.json && \
  echo "edit the policy first: replace BUCKET_NAME_PLACEHOLDER"

# or substitute in place, then verify against .env
sed -i "s/BUCKET_NAME_PLACEHOLDER/${S3_BUCKET}/g" iam/ec2-s3-least-privilege.json
grep -o "arn:aws:s3:::[^\"]*" iam/ec2-s3-least-privilege.json | sort -u
```

The bucket named here, the `S3_BUCKET` in `.env`, and the bucket you create must be the same string; the
application never contains a bucket literal, so the policy and the environment are the only two places to
keep in sync.

## 3. Launch EC2

```bash
aws ec2 run-instances \
  --image-id resolve:ssm:/aws/service/canonical/ubuntu/server/22.04/stable/current/amd64/hvm/ebs-gp2/ami-id \
  --instance-type t3.micro \
  --iam-instance-profile Name=CloudShareEC2Profile \
  --metadata-options 'HttpTokens=required,HttpEndpoint=enabled,HttpPutResponseHopLimit=2' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=cloudshare}]' \
  --query 'Instances[0].InstanceId' --output text
```

`--metadata-options` is not cosmetic. Two values matter for this deployment:

| Setting | Value | Why |
|---------|-------|-----|
| `HttpTokens` | `required` | enforces **IMDSv2** (session-token) and refuses IMDSv1. Do not set this to `optional`: it re-opens the SSRF credential-theft path. |
| `HttpPutResponseHopLimit` | `2` | the default is `1`, which counts only the instance. A container is one extra network hop, so with the default **boto3 inside Docker cannot reach the instance role** and fails with `NoCredentialsError`. |
| `HttpEndpoint` | `enabled` | required for the instance role to hand credentials to the process at all. |

If the instance already exists, set the same values in place:

```bash
aws ec2 modify-instance-metadata-options \
  --instance-id "$INSTANCE" \
  --http-tokens required \
  --http-put-response-hop-limit 2 \
  --http-endpoint enabled
```

The app does not hardcode any of this: botocore negotiates the IMDSv2 token flow automatically and falls
back gracefully when the endpoint is unreachable, which is why the failure surfaces as a clear
`no_credentials` reason on `/upload` instead of a stack trace.

Record the instance id, then create a least-privilege Security Group:

```bash
SG=$(aws ec2 create-security-group --group-name cloudshare-sg \
     --description "CloudShare demo" --query GroupId --output text)

aws ec2 authorize-security-group-ingress --group-id "$SG" \
  --protocol tcp --port 22 --cidr "$(curl -s ifconfig.me)/32"
aws ec2 authorize-security-group-ingress --group-id "$SG" \
  --protocol tcp --port 80 --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id "$SG" \
  --protocol tcp --port 8000-8001 --cidr "$(curl -s ifconfig.me)/32"
```

Do **not** open 5000. It is the container-internal port and is reached by Docker's port mapping only.

## 4. Install Docker on the instance

```bash
ssh -i key.pem ubuntu@<public-ip>
sudo apt-get update && sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker
```

## 5. Verify the role before deploying

```bash
aws sts get-caller-identity
# expect: arn:aws:sts::<acct>:assumed-role/CloudShareEC2S3Role/i-xxxx
```

If you get `Unable to locate credentials`, the instance profile is not attached — stop and fix it. Do
not add access keys as a workaround.

Then verify the **same identity is reachable from inside a container**, which is the case that actually
matters and the one the hop limit controls:

```bash
docker compose run --rm --entrypoint sh node1 -c \
  'curl -s -X PUT "http://169.254.169.254/latest/api/token" \
     -H "X-aws-ec2-metadata-token-ttl-seconds: 60" -o /dev/null -w "IMDSv2 token: %{http_code}\n"'
# expect: IMDSv2 token: 200

curl -s localhost:8000/readyz | jq '.storage'
# expect: {"connected": true, ..., "credential_source": "instance-role"}
```

A `401` from the token request means `HttpTokens` is not `enabled/required`. A `200` token followed by
`NoCredentialsError` in the app means the **hop limit is still 1** — the container can obtain a token but
the metadata response is dropped at the bridge. Both are configuration fixes, not code fixes.

## 6. Deploy the application

```bash
git clone <repository-url> cloudshare && cd cloudshare
cp .env.example .env
nano .env        # see the table below
chmod +x scripts/*.sh
./scripts/start.sh
```

The four values that must be edited, because they are environment-specific:

| Variable | Why it must change |
|----------|--------------------|
| `S3_BUCKET` | your bucket name; the IAM policy is scoped to it |
| `AWS_REGION` | must match the bucket's region, or boto3 returns a redirect error |
| `INTERNAL_TOKEN` | `openssl rand -hex 32`; identical in both containers |
| `PEER_PRIORITIES` | must list the **peer** with its priority, key matching `PEERS` exactly |

`docker-compose.yml` already sets `PEERS` and `PEER_PRIORITIES` for both services (`node1` → peer
`http://node2:5000` priority 20, and the mirror image), because the container hostnames are fixed. If you add
a third node, you must extend both variables and keep the keys byte-identical.

`scripts/start.sh` runs `Config.validate()` first and refuses to continue when peers are configured without
priorities, without `INTERNAL_TOKEN`, or when `FAILURE_TIMEOUT_SECONDS < 2 × HEARTBEAT_INTERVAL_SECONDS`.
That guard exists because a silently unset priority makes the Bully comparison inert while the app still
looks healthy — a defect found and fixed during the audit.

**Worker model is fixed at one process.** The image runs `gunicorn --workers 1 --threads 16`. Do not raise
`--workers` to "get more throughput": each extra worker process would hold its own copy of the election
state, so one container would report conflicting leaders. Scale with threads, and replicate with more
containers.

## 7. Verify the full path

```bash
docker compose ps                       # both services healthy
curl -s localhost:8000/healthz | jq     # role + leader
curl -s localhost:8000/readyz  | jq     # storage.connected == true
curl -s -F "file=@README.md" localhost:8000/upload | jq
aws s3api head-object --bucket "$S3_BUCKET" --key <object_key from response>
```

`head-object` returning the same `ContentLength` and `ETag` is the evidence that the object really is in
S3. A generated URL alone is not evidence.

## 8. Demonstrate failover

```bash
./scripts/test_cluster.sh ./README.md
```

The script uploads, stops the coordinator, waits for the timeout, prints the new leader, restarts the old
coordinator, and proves it rejoins as a follower.

## 9. Optional Nginx

```bash
docker compose --profile bonus up -d
for i in 1 2 3 4; do curl -s -o /dev/null -D - localhost/healthz | grep -i x-served-by; done
```

## 10. Cleanup

```bash
./scripts/cleanup.sh
```

It asks for a typed `yes` before each destructive action, empties the bucket before deleting it, and ends
by listing running instances so you can confirm nothing is still billable.

## Known failure modes

| Symptom | Diagnosis | Action |
|---------|-----------|--------|
| `NoCredentialsError` | instance profile missing, or IMDS hop limit is 1 | attach `CloudShareEC2Profile`; set `HttpPutResponseHopLimit=2` |
| `head_object` 404 after PUT | wrong prefix or bucket | check `S3_PREFIX` and `S3_BUCKET` |
| Both nodes leaders | bridge partition / duplicate priority | `docker network inspect cloudshare-net`, distinct priorities |
| 403 on internal routes | token mismatch | align `INTERNAL_TOKEN` then `docker compose up -d` |
| Higher node never wins election | peer `priority` is `null` in `/node/status` | fix `PEER_PRIORITIES` so its key matches the `PEERS` entry |
| Election stuck in `waiting` | winner died mid-contest | `ELECTION_TIMEOUT_SECONDS` re-runs it; look for `election-timeout` in logs |
| 403 from Nginx for `/internal/*` | expected | Nginx blocks `/internal/` so coordination frames never reach the public listener |