# Deployment on Ubuntu EC2

Every command below is executable as written. Replace the placeholders
(`<bucket>`, `<region>`, `<key.pem>`, `<public-ip>`, instance id) with your values.

> Order matters: the bucket and the role must exist before the containers start,
> otherwise the first upload returns `503 bucket_missing`.

---

## 1. Create the private S3 bucket + IAM role

Run on your laptop (AWS CLI v2 configured with an administrative profile):

```bash
cd CloudStore
./scripts/aws_provision.sh cloudstore-yourname-2026 us-east-1
```

What it does:

```bash
aws s3api create-bucket --bucket cloudstore-yourname-2026 --region us-east-1
aws s3api put-public-access-block --bucket cloudstore-yourname-2026 \
  --public-access-block-configuration \
  "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
aws s3api put-bucket-encryption --bucket cloudstore-yourname-2026 \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-versioning --bucket cloudstore-yourname-2026 \
  --versioning-configuration Status=Enabled
```

Then it renders `iam/ec2-s3-least-privilege.json` with your bucket name, creates
the policy `CloudStoreS3LeastPrivilege`, the role `CloudStoreEC2Role` with the
trust policy in `iam/ec2-trust-policy.json`, and the instance profile
`CloudStoreEC2Profile`.

Verify:

```bash
aws s3api get-public-access-block --bucket cloudstore-yourname-2026
aws s3api get-bucket-encryption    --bucket cloudstore-yourname-2026
aws iam get-role --role-name CloudStoreEC2Role \
  --query 'Role.AssumeRolePolicyDocument'
```

---

## 2. Launch the Ubuntu instance

Console → EC2 → Launch instance:

| Setting | Value |
|---|---|
| AMI | Ubuntu Server 24.04 LTS (22.04 also works) |
| Type | `t3.small` (2 vCPU, 2 GB) |
| Key pair | your existing `.pem` |
| IAM instance profile | **CloudStoreEC2Profile** ← the critical setting |
| Storage | 8–16 GB gp3 |
| Auto-assign public IP | enabled (or use an Elastic IP) |

Or with the CLI:

```bash
aws ec2 run-instances \
  --image-id ami-0ubuntu2404placeholder \
  --instance-type t3.small \
  --key-name <your-key-name> \
  --iam-instance-profile Name=CloudStoreEC2Profile \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=cloudstore}]'
```

Attaching the profile after launch also works:

```bash
aws ec2 associate-iam-instance-profile \
  --instance-id i-0123456789abcdef0 \
  --iam-instance-profile Name=CloudStoreEC2Profile
```

---

## 3. Security Groups

Inbound — expose only what the demo needs:

| Port | Source | Purpose |
|---|---|---|
| 22 | **your IP only** | SSH |
| 8000 | your IP (or `0.0.0.0/0` for the demo window) | node 1 |
| 8001 | your IP | node 2 |
| 80 | your IP | Nginx bonus |

Outbound: allow all (S3 needs HTTPS egress). **Never** open `5000` on the host:
that is the container port, reachable only on the Docker bridge. `/internal/*` is
never exposed publicly — Nginx returns 403 and the app requires a token anyway.

```bash
aws ec2 authorize-security-group-ingress --group-id sg-xxxx \
  --ip-permissions \
  'IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=203.0.113.4/32}]' \
  'IpProtocol=tcp,FromPort=8000,ToPort=8001,IpRanges=[{CidrIp=203.0.113.4/32}]' \
  'IpProtocol=tcp,FromPort=80,ToPort=80,IpRanges=[{CidrIp=203.0.113.4/32}]'
```

---

## 4. Bootstrap Docker on the instance

```bash
scp -i <key.pem> -r CloudStore ubuntu@<public-ip>:~/
ssh -i <key.pem> ubuntu@<public-ip>

bash ~/CloudStore/scripts/ec2_bootstrap.sh
newgrp docker          # or log out and back in
```

The script installs Docker Engine, the Compose plugin, the AWS CLI and make, then
proves the instance role works:

```
$ aws sts get-caller-identity
{
    "UserId": "AROA…:i-0123456789abcdef0",
    "Account": "123456789012",
    "Arn": "arn:aws:sts::123456789012:assumed-role/CloudStoreEC2Role/i-0123456789abcdef0"
}
```

That `assumed-role` ARN is the proof that no access key is anywhere in the
project. If the command fails, the instance profile is not attached — fix that
before continuing.

---

## 5. Configure the environment

```bash
cd ~/CloudStore
cp .env.example .env
python3 -c "import secrets; print('INTERNAL_TOKEN=' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('ADMIN_TOKEN=' + secrets.token_urlsafe(32))"
nano .env
```

Required edits:

```ini
ENVIRONMENT=production
STORAGE_BACKEND=s3
S3_BUCKET=cloudstore-yourname-2026
S3_REGION=us-east-1
INTERNAL_TOKEN=<paste the generated value>   # same on both nodes
ADMIN_TOKEN=<paste the generated value>
```

`docker-compose.yml` reads these. Node identity, priority, peers and peer
priorities are set per service there; do not put them in `.env`.

Validate before building:

```bash
docker run --rm --env-file .env -v "$PWD":/w -w /w python:3.12-slim \
  python scripts/validate_deployment.py
```

Expected: `[PASS] production configuration is valid`. If it complains about the
token or the local backend, the containers would have refused to start anyway.

---

## 6. Build and start both containers

```bash
docker compose up -d --build
docker compose ps
```

Expected: `cloudstore-node1` and `cloudstore-node2` both `Up (healthy)`.
`node2` waits for `node1` to become healthy before starting, so the first election
sees both peers.

```bash
docker compose logs -f node1
# … Heartbeat supervisor started (interval=2.0s, timeout=6.0s, peers=['http://cloudstore-node2:5000'])
# … Node 2 became coordinator for term N
```

---

## 7. Verify the cluster

```bash
python3 scripts/verify_cluster.py
```

Expected: 16 `[PASS]` lines ending with `All cluster checks passed.`
Node 2 (priority 20) must be the leader, and both nodes must report the same term
and the same document count.

```bash
curl -s localhost:8000/api/leader | python3 -m json.tool
curl -s localhost:8001/api/cluster/status | python3 -m json.tool
```

---

## 8. Verify a real S3 upload

```bash
python3 scripts/verify_upload_s3.py --base http://localhost:8000
```

Expected:

```
== POST http://localhost:8000/upload  (field name: file)
   HTTP 200
   document id : doc_…
   object key  : documents/doc_…/cloudstore-verification-….txt
   presigned   : https://…X-Amz-Signature=…
[PASS] object exists in s3://cloudstore-yourname-2026/documents/…
       size          : 36 bytes
       content type  : text/plain
       encryption    : AES256
```

Independent confirmation from the AWS CLI (second tool, same fact):

```bash
aws s3 ls s3://cloudstore-yourname-2026/documents/ --recursive
aws s3api head-object --bucket cloudstore-yourname-2026 \
  --key "documents/doc_…/cloudstore-verification-….txt"
```

---

## 9. Demonstrate failover

```bash
./scripts/test_cluster.sh
```

It stops the current leader, waits 11 s, asserts the survivor leads and still
answers `/api/documents`, restarts the victim, waits 12 s and asserts node 2 has
reclaimed leadership.

---

## 10. Nginx (bonus)

```bash
docker compose --profile lb up -d
python3 scripts/verify_nginx.py --requests 12
```

Expected: node 1 and node 2 both appear in the distribution, `/internal/*` and
`/api/admin/*` return 403 through port 80, and the page is reachable at
`http://<public-ip>/`.

---

## 11. What to check if something fails

```bash
docker compose logs --tail=80 node1
docker compose logs --tail=80 node2
curl -s localhost:8000/api/ready | python3 -m json.tool   # storage reason
curl -s localhost:8000/api/monitoring | python3 -m json.tool | head -40
docker inspect --format '{{.State.Health.Status}}' cloudstore-node1
```

| Symptom | Most likely cause |
|---|---|
| `Refusing to start in production with configuration problems` | placeholder `INTERNAL_TOKEN`, or `STORAGE_BACKEND=local` |
| `503 no_credentials` | instance profile not attached |
| `503 access_denied` | policy still contains `REPLACE_WITH_YOUR_BUCKET` |
| node 1 alone in the cluster | `PEERS` points at itself instead of node 2 |
| both nodes leader | wait one round trip; if it persists, check for `REJECT` in the logs |
| `port is already allocated` | another process owns 8000/8001 |

---

## 12. Teardown

See [CLEANUP.md](../CLEANUP.md). Do it immediately after the discussion.

```bash
docker compose --profile lb down --remove-orphans
./scripts/cleanup.sh --aws
```