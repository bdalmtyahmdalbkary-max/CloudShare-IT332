#!/usr/bin/env bash
# Stop containers and the shared network. No AWS resources are touched.
set -euo pipefail

cd "$(dirname "$0")/.."
docker compose --profile bonus down
echo "Containers and the cloudshare-net network are stopped and removed."
echo "Images remain cached; remove them with: docker image prune -a"
echo "No S3 objects or EC2 instances were modified."