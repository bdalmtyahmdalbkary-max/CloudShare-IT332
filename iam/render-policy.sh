#!/usr/bin/env bash
# Render iam/ec2-s3-least-privilege.json into a ready-to-attach policy for one bucket.
#
#   ./iam/render-policy.sh cloudshare-it332-example
#   -> iam/ec2-s3-least-privilege.rendered.json
#
# The template is never modified. This script fails loudly instead of guessing:
#   * a missing or illegal bucket name is rejected (S3 naming rules),
#   * the literal placeholder is rejected as the bucket name,
#   * the template must contain exactly four placeholders,
#   * the rendered file must be valid JSON and contain no placeholder.
set -euo pipefail

cd "$(dirname "$0")"

TEMPLATE="ec2-s3-least-privilege.json"
OUTPUT="ec2-s3-least-privilege.rendered.json"
PLACEHOLDER="BUCKET_NAME_PLACEHOLDER"
EXPECTED_PLACEHOLDERS=4

die() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }

BUCKET="${1:-}"
[[ -n "$BUCKET" ]] || die "usage: $0 <bucket-name>   (e.g. cloudshare-it332-example)"
[[ "$BUCKET" != "$PLACEHOLDER" ]] || die "refusing to render the placeholder itself; pass your real bucket name"
[[ "$BUCKET" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]] \
  || die "'$BUCKET' is not a legal S3 bucket name (3-63 chars, lowercase letters/digits/dots/hyphens)"
[[ ! "$BUCKET" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "'$BUCKET' looks like an IP address, not a bucket name"

[[ -f "$TEMPLATE" ]] || die "template $TEMPLATE not found"

found=$(grep -o "$PLACEHOLDER" "$TEMPLATE" 2>/dev/null | wc -l | tr -d ' ' || true)
[[ "$found" == "$EXPECTED_PLACEHOLDERS" ]] \
  || die "expected $EXPECTED_PLACEHOLDERS placeholders in $TEMPLATE, found $found — template changed, review it"

# sed with an alternate delimiter: bucket names contain dots and slashes appear in ARNs.
sed "s|${PLACEHOLDER}|${BUCKET}|g" "$TEMPLATE" > "$OUTPUT"

# grep exits 1 when a match count is zero, which under `pipefail` would abort the
# script on the success path — the "no placeholders left" case is the good case.
remaining=$(grep -o "$PLACEHOLDER" "$OUTPUT" 2>/dev/null | wc -l | tr -d ' ' || true)
[[ "$remaining" == "0" ]] || die "$remaining placeholders remain in $OUTPUT"

python3 - "$OUTPUT" <<'PY' || die "rendered policy is not valid JSON"
import json
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as handle:
    policy = json.load(handle)

resources = [
    resource
    for statement in policy["Statement"]
    for resource in (
        statement["Resource"] if isinstance(statement["Resource"], list) else [statement["Resource"]]
    )
]
for arn in resources:
    assert arn.startswith("arn:aws:s3:::"), f"unexpected resource ARN: {arn}"

print(f"valid JSON, {len(policy['Statement'])} statements, {len(resources)} resource ARNs")
PY

echo "Written: iam/$OUTPUT"
echo "Attach it with:"
echo "  aws iam put-role-policy --role-name CloudShareEC2S3Role \\"
echo "    --policy-name CloudShareLeastPrivilege \\"
echo "    --policy-document file://iam/$OUTPUT"