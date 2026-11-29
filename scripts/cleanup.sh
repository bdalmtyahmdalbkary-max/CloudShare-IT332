#!/usr/bin/env bash
# AWS cleanup. DESTRUCTIVE: requires an explicit typed confirmation per step.
set -euo pipefail

BUCKET=${S3_BUCKET:-cloudshare-bucket}
INSTANCE=${EC2_INSTANCE_ID:-}

confirm() {
  local prompt="$1"
  read -r -p "$prompt Type exactly 'yes' to continue: " answer
  [[ "$answer" == "yes" ]] || { echo "Aborted."; exit 1; }
}

echo "This will remove local containers, empty and delete the S3 bucket, and"
echo "optionally terminate the EC2 instance. Nothing runs until you confirm each step."

confirm "Stop containers and remove the Docker network?"
docker compose --profile bonus down
docker image prune -f

confirm "EMPTY bucket s3://${BUCKET}? (all objects will be deleted)"
aws s3 rm "s3://${BUCKET}" --recursive

confirm "DELETE bucket s3://${BUCKET}?"
aws s3 rb "s3://${BUCKET}"

if [[ -n "$INSTANCE" ]]; then
  confirm "TERMINATE EC2 instance ${INSTANCE}?"
  aws ec2 terminate-instances --instance-ids "$INSTANCE"
fi

echo
echo "Remaining running instances (should be empty):"
aws ec2 describe-instances \
  --filters Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text

echo "Review the AWS Billing console for any other billable resources (EBS, Elastic IPs)."