#!/usr/bin/env bash
# AWS teardown. DESTRUCTIVE: every step needs a typed "yes", nothing runs automatically.
#
# Usage:
#   S3_BUCKET=cloudshare-it332-example EC2_INSTANCE_ID=i-0123456789abcdef0 ./scripts/cleanup.sh
# (S3_BUCKET is an example name — use the same value as in .env)
#
# Deliberate design choices:
#   * The instance id must look like a real EC2 id AND carry the CloudShare name
#     tag, so a typo or a stale id cannot terminate an unrelated server.
#   * The bucket name must be passed explicitly and confirmed twice; there is no
#     default, because deleting the wrong bucket is unrecoverable.
#   * Object versions are removed as well, so a versioned bucket can be deleted
#     instead of failing with "bucket is not empty".
set -euo pipefail

REGION=${AWS_REGION:-us-east-1}
BUCKET=${S3_BUCKET:-}
INSTANCE=${EC2_INSTANCE_ID:-}
STACK_TAG=${STACK_TAG:-cloudshare}

hr() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$1" >&2; exit 1; }

confirm() {
  local prompt="$1"
  local answer
  read -r -p "$prompt Type exactly 'yes' to continue: " answer
  [[ "$answer" == "yes" ]] || die "Aborted by operator."
}

# Fail before touching anything if the AWS CLI is unusable or the credentials
# are missing. This turns a confusing mid-teardown error into one clear message.
hr "0. Preconditions"
command -v aws >/dev/null 2>&1 || die "AWS CLI is not installed."
aws sts get-caller-identity --region "$REGION" >/dev/null 2>&1 \
  || die "No usable AWS credentials. Configure a role/profile before running cleanup."
echo "Identity: $(aws sts get-caller-identity --region "$REGION" --query Arn --output text)"
echo "Region:   $REGION"

if [[ -n "$BUCKET" && ! "$BUCKET" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]]; then
  die "S3_BUCKET '$BUCKET' is not a legal bucket name."
fi

if [[ -n "$INSTANCE" && ! "$INSTANCE" =~ ^i-[0-9a-f]{8,17}$ ]]; then
  die "EC2_INSTANCE_ID '$INSTANCE' is not a valid instance id (expected i-xxxxxxxx)."
fi

# Refuse to terminate an instance that is not tagged as part of this project.
if [[ -n "$INSTANCE" ]]; then
  hr "1. Verify the instance belongs to this project"
  state=$(aws ec2 describe-instances --region "$REGION" --instance-ids "$INSTANCE" \
            --query 'Reservations[].Instances[].State.Name' --output text 2>/dev/null) \
    || die "Instance $INSTANCE not found in $REGION. Check the id and region."
  name=$(aws ec2 describe-instances --region "$REGION" --instance-ids "$INSTANCE" \
            --query "Reservations[].Instances[].Tags[?Key=='Name'].Value" --output text 2>/dev/null)
  echo "Instance: $INSTANCE  state: $state  Name tag: ${name:-<none>}"
  [[ "$name" == *"$STACK_TAG"* ]] \
    || die "Instance $INSTANCE has no '$STACK_TAG' Name tag. Refusing to terminate it."
fi

hr "2. Stop local containers"
confirm "Stop containers and remove the Docker network?"
docker compose --profile bonus down || echo "Containers already down or Docker unavailable; continuing."
docker image prune -f || true

if [[ -n "$BUCKET" ]]; then
  hr "3. Empty S3 bucket s3://$BUCKET"
  echo "This deletes every object in the bucket. It cannot be undone."
  aws s3api head-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null 2>&1 \
    || die "Bucket $BUCKET is not reachable (wrong name, wrong region, or missing permission)."

  # Confirm the operator typed the exact bucket name: the cheapest possible
  # protection against deleting a different bucket that happens to be exported.
  read -r -p "Retype the bucket name to confirm deletion: " typed
  [[ "$typed" == "$BUCKET" ]] || die "Bucket name mismatch. Aborted."

  confirm "EMPTY bucket $BUCKET? (all objects will be deleted)"
  aws s3 rm "s3://$BUCKET" --recursive --region "$REGION" \
    || die "Could not empty the bucket. Check s3:DeleteObject permission."

  # A versioned bucket still holds non-current versions after 's3 rm'.
  hr "4. Remove object versions and delete markers (if versioning is enabled)"
  versioning=$(aws s3api get-bucket-versioning --bucket "$BUCKET" --region "$REGION" \
                 --query Status --output text 2>/dev/null || echo "None")
  echo "Versioning status: ${versioning:-None}"
  if [[ "$versioning" == "Enabled" || "$versioning" == "Suspended" ]]; then
    python3 - "$BUCKET" "$REGION" <<'PY'
import json, subprocess, sys

bucket, region = sys.argv[1], sys.argv[2]

def aws(*args):
    return subprocess.run(["aws", *args, "--region", region],
                          capture_output=True, text=True, check=True).stdout

while True:
    raw = aws("s3api", "list-object-versions", "--bucket", bucket,
              "--max-items", "1000", "--output", "json")
    payload = json.loads(raw)
    batch = [
        {"Key": item["Key"], "VersionId": item["VersionId"]}
        for group in ("Versions", "DeleteMarkers")
        for item in payload.get(group, [])
    ]
    if not batch:
        break
    body = json.dumps({"Objects": batch, "Quiet": True})
    subprocess.run(["aws", "s3api", "delete-objects", "--bucket", bucket,
                    "--delete", body, "--region", region],
                   capture_output=True, text=True, check=True)
    print(f"  removed {len(batch)} version entries")
PY
    echo "Version cleanup done."
  else
    echo "Versioning is not enabled; nothing extra to remove."
  fi

  confirm "DELETE bucket $BUCKET?"
  aws s3 rb "s3://$BUCKET" --region "$REGION" \
    || die "Bucket still not empty or permission denied. Do not force-delete blindly."
  echo "Bucket deleted."
else
  echo
  echo "S3_BUCKET not set: skipping bucket deletion (pass it explicitly to include this step)."
fi

if [[ -n "$INSTANCE" ]]; then
  hr "5. Terminate EC2 instance"
  confirm "TERMINATE EC2 instance $INSTANCE?"
  aws ec2 terminate-instances --region "$REGION" --instance-ids "$INSTANCE" \
    --query 'TerminatingInstances[0].CurrentState.Name' --output text \
    || die "Termination failed. Check ec2:TerminateInstances permission."
  echo "Termination requested."
else
  echo
  echo "EC2_INSTANCE_ID not set: skipping instance termination (pass it explicitly to include this step)."
fi

hr "6. Verify nothing billable is left running"
aws ec2 describe-instances --region "$REGION" \
  --filters Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text

echo
echo "Review the AWS Billing console for leftovers: unattached EBS volumes,"
echo "Elastic IPs, load balancers and old snapshots are billed separately from EC2."