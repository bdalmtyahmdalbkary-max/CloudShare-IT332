#!/usr/bin/env bash
# Provision the AWS side of the project (Student 2's part).
#
# Creates: a private, encrypted, versioned S3 bucket + the least-privilege IAM
# policy/role/instance profile, and prints the exact commands to attach it.
#
#   ./scripts/aws_provision.sh <bucket-name> [region]
#
# Nothing here runs automatically during grading, and nothing is deleted.
set -euo pipefail

BUCKET="${1:?usage: aws_provision.sh <bucket-name> [region]}"
REGION="${2:-us-east-1}"
ROLE_NAME="${ROLE_NAME:-CloudStoreEC2Role}"
POLICY_NAME="${POLICY_NAME:-CloudStoreS3LeastPrivilege}"
PROFILE_NAME="${PROFILE_NAME:-CloudStoreEC2Profile}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo "==> region $REGION, bucket $BUCKET"

if [ "$REGION" = "us-east-1" ]; then
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION"
else
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION"
fi

echo "==> blocking all public access"
aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"

echo "==> enabling default encryption (AES256)"
aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

echo "==> enabling versioning"
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled

echo "==> rendering the least-privilege policy for this bucket"
RENDERED="$(mktemp)"
sed "s/REPLACE_WITH_YOUR_BUCKET/$BUCKET/g" \
  "$PROJECT_ROOT/iam/ec2-s3-least-privilege.json" > "$RENDERED"

POLICY_ARN="$(aws iam create-policy \
  --policy-name "$POLICY_NAME" \
  --policy-document "file://$RENDERED" \
  --query 'Policy.Arn' --output text)"
echo "    policy: $POLICY_ARN"

echo "==> creating role with the EC2 trust policy"
aws iam create-role \
  --role-name "$ROLE_NAME" \
  --assume-role-policy-document "file://$PROJECT_ROOT/iam/ec2-trust-policy.json" \
  --query 'Role.Arn' --output text

echo "==> attaching the policy"
aws iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn "$POLICY_ARN"

echo "==> creating the instance profile"
aws iam create-instance-profile --instance-profile-name "$PROFILE_NAME"
aws iam add-role-to-instance-profile --instance-profile-name "$PROFILE_NAME" --role-name "$ROLE_NAME"

rm -f "$RENDERED"

cat <<MSG

Done. Next steps:
  1. Create an Ubuntu 22.04/24.04 EC2 instance and attach the instance profile:
       aws ec2 associate-iam-instance-profile \\
         --instance-id <id> --iam-instance-profile Name=$PROFILE_NAME
  2. Open inbound TCP 22 (your IP), 8000 and 8001 (demo) and 80 (nginx bonus).
  3. On the instance, confirm the role works:
       aws sts get-caller-identity
       curl -s http://169.254.169.254/latest/meta-data/iam/security-credentials/
  4. Copy the project over and run: docker compose up -d --build

MSG