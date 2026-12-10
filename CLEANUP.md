# AWS Cleanup and Cost Management

**Do this immediately after the oral discussion.** An idle `t3.small` plus a small
bucket keeps billing: EC2 by the hour, EBS by the GB-month, S3 by stored bytes and
requests.

> Nothing in this project deletes cloud resources automatically. Every destructive
> command below asks for an explicit confirmation or requires you to type a value.
> That is deliberate: a script that silently terminates an instance is dangerous.

---

## 0. Before you delete anything

```bash
# What exists and what it costs
aws ec2 describe-instances \
  --filters "Name=tag:Name,Values=cloudstore" \
  --query 'Reservations[].Instances[].[InstanceId,State.Name,InstanceType,PublicIpAddress]' \
  --output table

aws s3 ls
aws s3 ls s3://cloudstore-yourname-2026 --recursive --summarize | tail -5

aws iam list-roles --query "Roles[?contains(RoleName,'CloudStore')].[RoleName,Arn]" --output table
```

Capture the evidence you need **before** deleting: the demo screenshots, the
`head-object` output, and this repository. The code is your submission; the AWS
resources are not.

**Checklist — tick each one only when the command output confirms it.**

- [ ] Containers stopped
- [ ] Bucket emptied and deleted
- [ ] EC2 instance terminated
- [ ] Security Group removed (if it was created for this project)
- [ ] IAM role, policy and instance profile deleted
- [ ] Billing console shows no running instance
- [ ] Local files contain no credentials

---

## 1. Stop the application containers

```bash
cd ~/CloudStore
docker compose --profile lb down --remove-orphans
docker ps -a --filter name=cloudstore      # expect: no rows
```

Optional: reclaim disk on a small volume.

```bash
docker image prune -f
docker system df
```

> Do **not** run `docker system prune -a --volumes` on a shared machine: it deletes
> images and volumes belonging to other projects.

---

## 2. Empty and delete the S3 bucket

A bucket must be empty before it can be deleted, including all object versions if
versioning was enabled.

```bash
BUCKET=cloudstore-yourname-2026

# 2a. Check what is inside
aws s3 ls "s3://$BUCKET" --recursive --human-readable --summarize | tail -3

# 2b. Remove current objects
aws s3 rm "s3://$BUCKET" --recursive

# 2c. Remove non-current versions (versioning was enabled by aws_provision.sh)
aws s3api list-object-versions --bucket "$BUCKET" \
  --query 'Versions[].{Key:Key,VersionId:VersionId}' --output text \
  | while read -r key version; do
      [ -n "$key" ] && aws s3api delete-object --bucket "$BUCKET" --key "$key" --version-id "$version"
    done

# 2d. Remove delete markers
aws s3api list-object-versions --bucket "$BUCKET" \
  --query 'DeleteMarkers[].{Key:Key,VersionId:VersionId}' --output text \
  | while read -r key version; do
      [ -n "$key" ] && aws s3api delete-object --bucket "$BUCKET" --key "$key" --version-id "$version"
    done

# 2e. Delete the bucket
aws s3api delete-bucket --bucket "$BUCKET" --region us-east-1

# 2f. Verify
aws s3 ls | grep "$BUCKET" || echo "bucket deleted"
```

The helper script wraps 2a–2f with confirmations:

```bash
# Preview first: prints every AWS call, changes nothing
./scripts/cleanup.sh --aws --dry-run --bucket cloudstore-yourname-2026 --instance-id i-0123456789abcdef0

# Execute: empties versions, deletes the bucket, terminates the instance
./scripts/cleanup.sh --aws --bucket cloudstore-yourname-2026 --instance-id i-0123456789abcdef0
```

Add `--no-wait` to skip waiting for the instance to reach `terminated`, and
`--force` only in an automated context where the typed confirmation is impossible.

---

## 3. Terminate the EC2 instance

Console → EC2 → Instances → select `cloudstore` → **Instance state → Terminate
instance**. Then confirm the attached EBS volume is deleted (default for the root
volume on termination).

CLI:

```bash
INSTANCE_ID=i-0123456789abcdef0
aws ec2 terminate-instances --instance-ids "$INSTANCE_ID"
aws ec2 wait instance-terminated --instance-ids "$INSTANCE_ID"
aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[].Instances[].State.Name' --output text   # terminated
```

Verify no billable instance remains:

```bash
aws ec2 describe-instances \
  --filters "Name=instance-state-name,Values=running,pending,stopping,stopped" \
  --query 'Reservations[].Instances[].[InstanceId,InstanceType,State.Name]' \
  --output table
```

An **Elastic IP that is not attached** is billed separately. Release it if you
allocated one:

```bash
aws ec2 describe-addresses --query 'Addresses[].[AllocationId,PublicIp,AssociationId]' --output table
aws ec2 release-address --allocation-id eipalloc-xxxxxxxx
```

---

## 4. Remove IAM resources

Order matters: detach the policy, remove the role from the profile, delete the
profile, then the role and policy.

```bash
ROLE=CloudStoreEC2Role
POLICY_NAME=CloudStoreS3LeastPrivilege
PROFILE=CloudStoreEC2Profile

POLICY_ARN=$(aws iam list-policies --scope Local \
  --query "Policies[?PolicyName=='$POLICY_NAME'].Arn" --output text)

aws iam remove-role-from-instance-profile \
  --instance-profile-name "$PROFILE" --role-name "$ROLE"
aws iam delete-instance-profile --instance-profile-name "$PROFILE"
aws iam detach-role-policy --role-name "$ROLE" --policy-arn "$POLICY_ARN"
aws iam delete-role --role-name "$ROLE"
aws iam delete-policy --policy-arn "$POLICY_ARN"

# Verify
aws iam get-role --role-name "$ROLE" 2>&1 | grep -i "NoSuchEntity" \
  && echo "role deleted"
```

Keep the JSON files in `iam/` — they are part of your submission and cost nothing.

---

## 5. Security Group

If you created a dedicated group:

```bash
aws ec2 describe-security-groups \
  --filters "Name=group-name,Values=cloudstore-sg" \
  --query 'SecurityGroups[].GroupId' --output text

aws ec2 delete-security-group --group-id sg-xxxxxxxx
```

If you used the default group of a terminated instance's VPC, leave it: it is
shared and costs nothing. Closing the inbound rules is enough:

```bash
aws ec2 revoke-security-group-ingress --group-id sg-xxxxxxxx \
  --ip-permissions \
  'IpProtocol=tcp,FromPort=8000,ToPort=8001,IpRanges=[{CidrIp=0.0.0.0/0}]'
```

---

## 6. Local cleanup

```bash
# Local development mirror (only if you used STORAGE_BACKEND=local)
rm -rf instance/storage

# Never committed, but delete it so a credential cannot linger in a shared folder
rm -f .env

# Python artefacts
rm -rf .pytest_cache __pycache__ app/__pycache__ */__pycache__
```

Check the repository for anything that looks like a credential before you hand it
in:

```bash
grep -rnE "AKIA[0-9A-Z]{16}|aws_secret_access_key|-----BEGIN (RSA )?PRIVATE KEY-----" . \
  --exclude-dir=.git || echo "no credentials found"
```

Also confirm `.env` is ignored:

```bash
git check-ignore -v .env      # expect: .gitignore:N:.env
```

---

## 7. Confirm nothing is still billing

```bash
# EC2 instances still up
aws ec2 describe-instances \
  --filters "Name=instance-state-name,Values=running,pending,stopped" \
  --query 'length(Reservations[].Instances[])' --output text

# Buckets still present
aws s3 ls | wc -l

# Volumes still attached to nothing
aws ec2 describe-volumes --filters "Name=status,Values=available" \
  --query 'Volumes[].[VolumeId,Size,CreateTime]' --output table
```

Then check **Billing → Cost Explorer** filtered by service for the last two days.
EC2 and S3 charges should be flat at zero going forward. Small residual charges for
the hours you did run are expected and normal.

---

## 8. Cost expectations (so nobody is surprised)

| Resource | Typical course usage | Approximate cost |
|---|---|---|
| `t3.small` EC2 | 20 hours | a few US cents per hour |
| 8–16 GB gp3 EBS | 20 hours | negligible |
| S3 standard | < 100 MB, few hundred requests | well under a cent |
| Data transfer out | a few MB during the demo | negligible |
| Elastic IP (unattached) | if forgotten | billed hourly — release it |

The realistic risk is not the hourly rate; it is **forgetting to terminate**. A
`t3.small` left running for a month costs more than the entire demonstration.

---

## 9. If the examiner asks you to keep it running

You may keep the instance for a few days, but then:

```bash
# Stop (not terminate) to avoid compute charges while keeping the disk
aws ec2 stop-instances --instance-ids "$INSTANCE_ID"
```

A stopped instance still bills for its EBS volume, and its public IP changes on
restart unless you attached an Elastic IP. Deleting the bucket while the instance is
stopped is safe — the containers will simply report `503 bucket_missing` when
started again.

---

## 10. Order of operations, one last time

```
1. stop containers          docker compose down
2. empty bucket             aws s3 rm --recursive (+ versions)
3. delete bucket            aws s3api delete-bucket
4. terminate instance       aws ec2 terminate-instances
5. release Elastic IP       aws ec2 release-address
6. delete IAM profile/role/policy
7. delete Security Group    (if dedicated)
8. remove local .env + mirror
9. verify in Billing
```

Steps 2 and 3 are irreversible. Steps 4–7 are irreversible too. Do not run any of
them until your screenshots, your `head-object` evidence and your repository are
safely stored.