#!/usr/bin/env bash
# Bootstrap a fresh Ubuntu EC2 instance for the demonstration.
#
#   scp -r cloudstore ubuntu@<ip>:~/
#   ssh ubuntu@<ip> 'bash ~/cloudstore/scripts/ec2_bootstrap.sh'
#
# Installs Docker Engine + Compose plugin, the AWS CLI and make, then prints the
# remaining steps. It does not start the application: you need to fill in .env
# with the bucket name first.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo"
else
  SUDO=""
fi

echo "==> updating packages"
$SUDO apt-get update -y
$SUDO apt-get install -y --no-install-recommends ca-certificates curl gnupg git make unzip

echo "==> installing the AWS CLI v2 (for verification commands)"
if ! command -v aws >/dev/null 2>&1; then
  TMP_DIR="$(mktemp -d)"
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "$TMP_DIR/awscliv2.zip"
  unzip -q "$TMP_DIR/awscliv2.zip" -d "$TMP_DIR"
  $SUDO "$TMP_DIR/aws/install"
  rm -rf "$TMP_DIR"
fi

echo "==> installing Docker Engine from the official repository"
if ! command -v docker >/dev/null 2>&1; then
  $SUDO install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    | $SUDO gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  $SUDO chmod a+r /etc/apt/keyrings/docker.gpg
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    | $SUDO tee /etc/apt/sources.list.d/docker.list > /dev/null
  $SUDO apt-get update -y
  $SUDO apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

$SUDO systemctl enable --now docker
$SUDO usermod -aG docker "${SUDO_USER:-$USER}" || true

echo "==> verifying the instance role supplies credentials"
if aws sts get-caller-identity >/dev/null 2>&1; then
  aws sts get-caller-identity
else
  echo "!! no AWS credentials found. Attach the CloudStoreEC2Profile instance profile" >&2
  echo "   to this instance; the application must never hold access keys." >&2
fi

cat <<'MSG'

Docker is installed. Next:
  1. cd into the project and copy the environment file:
       cp .env.example .env
  2. Set S3_BUCKET, S3_REGION, a strong INTERNAL_TOKEN and ADMIN_TOKEN.
  3. Build and start both containers:
       docker compose up -d --build
  4. Verify the cluster:
       python3 scripts/verify_cluster.py
  5. Verify a real S3 upload:
       python3 scripts/verify_upload_s3.py

Log out and back in once so the docker group membership applies.
MSG