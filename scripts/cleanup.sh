#!/usr/bin/env bash
# Stop local CloudStore resources. Safe by default: it touches nothing in AWS
# unless you pass --aws, and even then it asks for explicit confirmation.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> stopping containers"
if command -v docker >/dev/null 2>&1; then
  docker compose --profile lb down --remove-orphans || true
else
  echo "    docker is not installed; nothing to stop"
fi

if [ "${1:-}" != "--aws" ]; then
  cat <<'MSG'

Local resources are stopped. AWS resources were NOT touched.

To remove the cloud resources as well (this is billable-resource cleanup and
must be done right after the discussion), follow CLEANUP.md or re-run with:

    ./scripts/cleanup.sh --aws

MSG
  exit 0
fi

echo
echo "!! This will EMPTY and DELETE your S3 bucket and TERMINATE the EC2 instance."
read -r -p "Type the bucket name to confirm: " BUCKET
if [ -z "$BUCKET" ]; then
  echo "aborted"
  exit 1
fi

read -r -p "Type 'terminate' to also terminate the EC2 instance: " CONFIRM
if [ "$CONFIRM" != "terminate" ]; then
  echo "aborted"
  exit 1
fi

echo "==> emptying s3://$BUCKET"
aws s3 rm "s3://$BUCKET" --recursive

echo "==> deleting bucket $BUCKET"
aws s3api delete-bucket --bucket "$BUCKET"

echo "==> remaining S3 buckets"
aws s3 ls

cat <<'MSG'

Bucket removed. Remaining manual steps (documented in CLEANUP.md):
  - terminate the EC2 instance from the console or:
      aws ec2 terminate-instances --instance-ids <instance-id>
  - detach and delete the IAM role profile/policy if the course is finished.

Never delete resources you cannot recreate before the evaluation.
MSG