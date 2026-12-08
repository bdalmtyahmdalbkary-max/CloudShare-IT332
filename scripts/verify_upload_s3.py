#!/usr/bin/env python3
"""Prove that an uploaded file really exists inside the S3 bucket.

Run on the EC2 host (or anywhere with the instance role / a configured profile):

    python3 scripts/verify_upload_s3.py
    python3 scripts/verify_upload_s3.py --base http://localhost:8000
    python3 scripts/verify_upload_s3.py --object-key documents/doc_xxx/file.pdf

The script uploads a small marker file through the official ``POST /upload``
endpoint, then asks the bucket directly with ``head_object``. The second read is
independent of the API response, which is the point: it is evidence, not a
restatement of the application's own claim.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import uuid

import requests

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:  # pragma: no cover - operator-facing message
    print("boto3 is required: pip install -r requirements.txt", file=sys.stderr)
    raise SystemExit(2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify CloudStore uploads land in S3")
    parser.add_argument("--base", default="http://localhost:8000", help="node base URL")
    parser.add_argument("--bucket", default=None, help="bucket name (defaults to S3_BUCKET)")
    parser.add_argument("--region", default=None, help="region (defaults to S3_REGION)")
    parser.add_argument("--object-key", default=None, help="verify an existing key instead of uploading")
    args = parser.parse_args()

    import os

    bucket = args.bucket or os.environ.get("S3_BUCKET")
    region = args.region or os.environ.get("S3_REGION") or "us-east-1"
    if not bucket:
        print("S3_BUCKET is not set; pass --bucket or export S3_BUCKET", file=sys.stderr)
        return 2

    # No credentials are passed: the default provider chain resolves them from
    # the EC2 instance profile, exactly like the application does.
    s3 = boto3.client("s3", region_name=region)

    if args.object_key:
        key = args.object_key
        print(f"== head_object s3://{bucket}/{key}")
    else:
        marker = f"cloudstore-verification-{uuid.uuid4().hex[:8]}.txt"
        body = b"CloudStore S3 verification marker\n"
        print(f"== POST {args.base}/upload  (field name: file)")
        response = requests.post(
            f"{args.base}/upload",
            files={"file": (marker, io.BytesIO(body), "text/plain")},
            data={"category": "Other", "description": "verification marker"},
            timeout=30,
        )
        print(f"   HTTP {response.status_code}")
        payload = response.json()
        if response.status_code != 200 or not payload.get("success"):
            print(json.dumps(payload, indent=2), file=sys.stderr)
            return 1
        document = payload["document"]
        key = document["object_key"]
        print(f"   document id : {document['id']}")
        print(f"   object key  : {key}")
        print(f"   presigned   : {payload['url'][:90]}...")

    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        print(f"[FAIL] head_object failed: {code}", file=sys.stderr)
        if code in {"403", "AccessDenied"}:
            print("       the instance role is missing s3:GetObject on this prefix", file=sys.stderr)
        return 1
    except BotoCoreError as exc:
        print(f"[FAIL] could not reach S3: {exc}", file=sys.stderr)
        return 1

    print(f"[PASS] object exists in s3://{bucket}/{key}")
    print(f"       size          : {head['ContentLength']} bytes")
    print(f"       content type  : {head.get('ContentType')}")
    print(f"       encryption    : {head.get('ServerSideEncryption')}")
    print(f"       etag          : {str(head.get('ETag', '')).strip(chr(34))}")

    if head.get("ServerSideEncryption") != "AES256":
        print("[WARN] object is not encrypted with AES256; check the IAM deny rule", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())