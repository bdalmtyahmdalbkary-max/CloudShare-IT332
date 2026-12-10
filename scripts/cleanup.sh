#!/usr/bin/env bash
#
# CloudStore teardown. Two independent scopes, both opt-in:
#
#   ./scripts/cleanup.sh                  stop local containers only
#   ./scripts/cleanup.sh --aws ...        plus AWS resources (bucket + instance)
#
# Usage:
#   ./scripts/cleanup.sh [--aws] [--dry-run]
#                        [--bucket NAME] [--region REGION]
#                        [--instance-id i-xxxx]
#                        [--no-wait] [--force]
#
# Safety rules baked into this script:
#   * Nothing destructive happens without an explicit typed confirmation.
#   * --dry-run prints the exact AWS calls and changes nothing.
#   * The region is verified against the bucket location before deletion.
#   * The instance is verified to exist and belong to the expected project tag
#     before it is terminated.
#   * IAM resources are NEVER deleted here: the script only prints the manual
#     commands, because an instance profile may be shared with other projects.
#   * A versioned bucket is emptied with list-object-versions, not just
#     `aws s3 rm`, otherwise delete-bucket fails and leaves a half-cleaned state.
#
set -euo pipefail

cd "$(dirname "$0")/.."

# --- defaults -------------------------------------------------------------

DO_AWS=0
DRY_RUN=0
WAIT_FOR_TERMINATION=1
ASSUME_YES=0
BUCKET="${S3_BUCKET:-}"
REGION="${S3_REGION:-us-east-1}"
INSTANCE_ID="${INSTANCE_ID:-}"
EXPECTED_NAME_TAG="${EXPECTED_NAME_TAG:-cloudstore}"

usage() {
  sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --aws) DO_AWS=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --no-wait) WAIT_FOR_TERMINATION=0 ;;
    --force|-y) ASSUME_YES=1 ;;
    --bucket) BUCKET="${2:-}"; shift ;;
    --bucket=*) BUCKET="${1#*=}" ;;
    --region) REGION="${2:-}"; shift ;;
    --region=*) REGION="${1#*=}" ;;
    --instance-id) INSTANCE_ID="${2:-}"; shift ;;
    --instance-id=*) INSTANCE_ID="${1#*=}" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

log()  { printf '%s\n' "==> $*"; }
warn() { printf '%s\n' "!!  $*" >&2; }

run() {
  # Echo every mutation; skip it entirely in dry-run mode.
  printf '    $ %s\n' "$*"
  if [ "$DRY_RUN" -eq 1 ]; then
    return 0
  fi
  "$@"
}

require_aws_cli() {
  if ! command -v aws >/dev/null 2>&1; then
    warn "the AWS CLI is not installed; install it or perform these steps in the console"
    exit 1
  fi
}

confirm() {
  # $1 = prompt, $2 = exact word the operator must type
  if [ "$ASSUME_YES" -eq 1 ]; then
    printf '%s\n' "    auto-confirmed (--force): $1"
    return 0
  fi
  local answer=""
  read -r -p "$1 Type '$2' to continue: " answer
  if [ "$answer" != "$2" ]; then
    warn "aborted: confirmation word did not match"
    exit 1
  fi
}

# --- 1. local containers --------------------------------------------------

log "stopping local containers"
if command -v docker >/dev/null 2>&1; then
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "    \$ docker compose --profile lb down --remove-orphans"
  else
    docker compose --profile lb down --remove-orphans || \
      warn "docker compose down reported an error; check 'docker ps -a'"
  fi
else
  echo "    docker is not installed; nothing to stop"
fi

if [ "$DO_AWS" -eq 0 ]; then
  cat <<'MSG'

Local resources are stopped. AWS resources were NOT touched.

To remove the cloud resources too, run:

    ./scripts/cleanup.sh --aws --bucket <bucket> --instance-id <i-...> --dry-run
    ./scripts/cleanup.sh --aws --bucket <bucket> --instance-id <i-...>

MSG
  exit 0
fi

# --- 2. AWS preconditions -------------------------------------------------

require_aws_cli

if [ -z "$BUCKET" ]; then
  warn "no bucket given: pass --bucket NAME or export S3_BUCKET"
  exit 2
fi

if [ -z "$INSTANCE_ID" ]; then
  warn "no instance given: pass --instance-id i-... (use --dry-run to preview)"
  warn "the bucket can still be removed alone by exporting SKIP_INSTANCE=1"
  if [ "${SKIP_INSTANCE:-0}" != "1" ]; then
    exit 2
  fi
fi

log "resolving AWS identity"
run aws sts get-caller-identity

log "verifying bucket location matches region $REGION"
BUCKET_REGION="$(aws s3api get-bucket-location --bucket "$BUCKET" \
  --query 'LocationConstraint' --output text 2>/dev/null || true)"
# us-east-1 is reported as "None" or as an empty string.
case "$BUCKET_REGION" in
  None|null|"") BUCKET_REGION="us-east-1" ;;
esac
if [ "$BUCKET_REGION" != "$REGION" ]; then
  warn "bucket $BUCKET lives in $BUCKET_REGION but --region is $REGION"
  warn "re-run with --region $BUCKET_REGION (nothing was changed)"
  exit 1
fi
echo "    bucket region confirmed: $BUCKET_REGION"

if [ -n "$INSTANCE_ID" ]; then
  log "verifying instance $INSTANCE_ID"
  INSTANCE_STATE="$(aws ec2 describe-instances \
    --region "$REGION" \
    --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null || true)"
  if [ -z "$INSTANCE_STATE" ] || [ "$INSTANCE_STATE" = "None" ]; then
    warn "instance $INSTANCE_ID was not found in $REGION"
    exit 1
  fi
  INSTANCE_NAME="$(aws ec2 describe-instances \
    --region "$REGION" --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].Tags[?Key==`Name`].Value | [0]' \
    --output text 2>/dev/null || true)"
  echo "    state=$INSTANCE_STATE name=${INSTANCE_NAME:-<none>}"
  if [ "$INSTANCE_STATE" = "terminated" ]; then
    echo "    instance is already terminated; skipping termination"
    INSTANCE_ID=""
  elif [ "$INSTANCE_NAME" != "$EXPECTED_NAME_TAG" ]; then
    warn "instance name tag is '${INSTANCE_NAME:-<none>}', expected '$EXPECTED_NAME_TAG'"
    warn "set EXPECTED_NAME_TAG=<tag> if this really is your project's instance"
    exit 1
  fi
fi

# --- 3. confirmation ------------------------------------------------------

cat <<MSG

About to do the following in region $REGION:
  1. permanently delete every object AND every object version in
     s3://$BUCKET
  2. delete the bucket s3://$BUCKET
$( [ -n "$INSTANCE_ID" ] && echo "  3. terminate EC2 instance $INSTANCE_ID (all local disk is lost)" )

IAM roles, policies and instance profiles are NOT deleted by this script.

MSG

if [ "$DRY_RUN" -eq 1 ]; then
  warn "dry-run: no changes will be made"
else
  confirm "This cannot be undone." "$BUCKET"
fi

# --- 4. empty the bucket (versions included) ------------------------------

log "emptying s3://$BUCKET (current objects)"
run aws s3 rm "s3://$BUCKET" --recursive --region "$REGION"

# `aws s3 rm --recursive` leaves old versions behind on a versioned bucket, and
# S3 refuses to delete a bucket that still holds versions or delete markers.
# Process them in batches of 1000, the API limit for delete-objects.
empty_versions() {
  local kind="$1"   # Versions | DeleteMarkers
  while true; do
    local payload
    payload="$(aws s3api list-object-versions \
      --bucket "$BUCKET" --region "$REGION" \
      --query "{Objects: ${kind}[0:1000].{Key:Key,VersionId:VersionId}}" \
      --output json 2>/dev/null || echo '{"Objects":[]}')"

    if [ "$(printf '%s' "$payload" | python3 -c 'import json,sys;print(len(json.load(sys.stdin).get("Objects") or []))' 2>/dev/null || echo 0)" = "0" ]; then
      echo "    no remaining $kind entries"
      return 0
    fi

    printf '    $ aws s3api delete-objects --bucket %s (%s batch)\n' "$BUCKET" "$kind"
    if [ "$DRY_RUN" -eq 1 ]; then
      return 0
    fi
    aws s3api delete-objects \
      --bucket "$BUCKET" --region "$REGION" \
      --delete "$payload" >/dev/null
  done
}

if aws s3api get-bucket-versioning --bucket "$BUCKET" --region "$REGION" \
     --query 'Status' --output text 2>/dev/null | grep -qi enabled; then
  log "versioning is enabled: removing non-current versions and delete markers"
  empty_versions Versions
  empty_versions DeleteMarkers
else
  log "versioning is not enabled: nothing extra to remove"
fi

# --- 5. delete the bucket -------------------------------------------------

log "deleting bucket s3://$BUCKET"
if ! run aws s3api delete-bucket --bucket "$BUCKET" --region "$REGION"; then
  warn "bucket deletion failed; the usual cause is remaining object versions"
  warn "inspect with: aws s3api list-object-versions --bucket $BUCKET --region $REGION"
  exit 1
fi

# --- 6. terminate the instance -------------------------------------------

if [ -n "$INSTANCE_ID" ]; then
  log "terminating instance $INSTANCE_ID"
  run aws ec2 terminate-instances --region "$REGION" --instance-ids "$INSTANCE_ID"

  if [ "$WAIT_FOR_TERMINATION" -eq 1 ] && [ "$DRY_RUN" -eq 0 ]; then
    log "waiting for termination (Ctrl-C is safe; the request is already accepted)"
    aws ec2 wait instance-terminated --region "$REGION" --instance-ids "$INSTANCE_ID" \
      && echo "    instance terminated"
  fi
fi

# --- 7. verification + manual follow-ups ---------------------------------

log "remaining S3 buckets in $REGION"
aws s3api list-buckets --query 'Buckets[].Name' --output text 2>/dev/null | tr '\t' '\n' || true

cat <<'MSG'

Done. Still manual, on purpose:

  IAM (only when the course is finished and no other instance uses the profile):
      PROFILE=CloudStoreEC2Profile ROLE=CloudStoreEC2Role
      POLICY_ARN=$(aws iam list-policies --scope Local \
        --query "Policies[?PolicyName=='CloudStoreS3LeastPrivilege'].Arn" --output text)
      aws iam remove-role-from-instance-profile \
        --instance-profile-name "$PROFILE" --role-name "$ROLE"
      aws iam delete-instance-profile --instance-profile-name "$PROFILE"
      aws iam detach-role-policy --role-name "$ROLE" --policy-arn "$POLICY_ARN"
      aws iam delete-role --role-name "$ROLE"
      aws iam delete-policy --policy-arn "$POLICY_ARN"

  Elastic IP (unattached addresses are billed hourly):
      aws ec2 describe-addresses --query 'Addresses[].[AllocationId,PublicIp]' --output table

  Security Group (only if it was dedicated to this project):
      aws ec2 describe-security-groups \
        --filters "Name=group-name,Values=cloudstore-sg" --output table

Never delete a resource you cannot recreate before the evaluation.
MSG