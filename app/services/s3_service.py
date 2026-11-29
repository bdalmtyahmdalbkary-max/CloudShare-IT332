"""S3 integration.

Credentials are never supplied in code. boto3 walks its default provider chain
and, on EC2, finds the instance profile's rotating temporary credentials through
IMDSv2 (botocore negotiates the token-based flow automatically; see
``docs/DEPLOYMENT.md`` for the container hop-limit requirement).

Failures are classified instead of flattened, because "S3 is down" and "the IAM
role cannot write to this bucket" need different fixes. The classification is
logged in full and summarised to the client with a non-sensitive ``reason``.
"""

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
)

from app.config import Config

logger = logging.getLogger(__name__)

# Machine-readable causes. These are safe to return: they describe the class of
# problem, never an ARN, account id, bucket policy or credential.
REASON_CONNECTIVITY = "connectivity"
REASON_CREDENTIALS = "no_credentials"
REASON_BUCKET_MISSING = "bucket_missing"
REASON_ACCESS_DENIED = "access_denied"
REASON_UNKNOWN = "unknown"

_DENIED_CODES = {
    "AccessDenied",
    "AllAccessDisabled",
    "InvalidAccessKeyId",
    "SignatureDoesNotMatch",
    "403",
}
_MISSING_BUCKET_CODES = {"NoSuchBucket", "404", "NotFound"}


class StorageUnavailable(Exception):
    """Raised when S3 cannot be used; routes translate this into HTTP 503.

    ``reason`` is the classified cause, ``detail`` is for logs only.
    """

    def __init__(self, reason: str = REASON_UNKNOWN, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail or reason


def _classify(exc: BaseException) -> str:
    """Map a boto exception onto a stable, non-sensitive reason code."""
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        return REASON_CREDENTIALS
    if isinstance(exc, (ConnectTimeoutError, EndpointConnectionError)):
        return REASON_CONNECTIVITY
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in _DENIED_CODES or status == 403:
            return REASON_ACCESS_DENIED
        if code in _MISSING_BUCKET_CODES or status == 404:
            # A 404 on an object operation can also mean "key missing". The
            # caller decides which one it was; both are reported as bucket_missing
            # only when the operation addressed the bucket itself.
            return REASON_BUCKET_MISSING
        if status is not None and int(status) >= 500:
            return REASON_CONNECTIVITY
        return REASON_UNKNOWN
    if isinstance(exc, BotoCoreError):
        return REASON_CONNECTIVITY
    return REASON_UNKNOWN


class S3Service:
    def __init__(self) -> None:
        self.bucket = Config.S3_BUCKET
        try:
            # No access_key / secret_key arguments on purpose: the default
            # provider chain is what makes the EC2 instance role work.
            self._client = boto3.client("s3", region_name=Config.S3_REGION)
        except Exception as exc:  # noqa: BLE001 - construction can fail on bad config
            raise StorageUnavailable(_classify(exc), f"cannot create S3 client: {exc}") from exc

    def build_key(self, safe_name: str) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stem, extension = os.path.splitext(safe_name)
        return f"{Config.S3_PREFIX}{stamp}-{uuid.uuid4().hex[:10]}-{stem[:60]}{extension.lower()}"

    def upload(self, file_stream, key: str, content_type: str) -> str:
        if not self.bucket:
            raise StorageUnavailable(REASON_BUCKET_MISSING, "S3_BUCKET is not configured")
        try:
            self._client.upload_fileobj(
                file_stream,
                self.bucket,
                key,
                ExtraArgs={"ContentType": content_type, "ServerSideEncryption": "AES256"},
            )
        except (BotoCoreError, ClientError) as exc:
            reason = _classify(exc)
            logger.error("S3 upload failed (reason=%s) for key=%s: %s", reason, key, exc)
            raise StorageUnavailable(reason, str(exc)) from exc
        return key

    def verify(self, key: str) -> dict:
        """Prove the object exists by reading its metadata back from S3."""
        try:
            head = self._client.head_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            reason = _classify(exc)
            logger.error("S3 verification failed (reason=%s) for key=%s: %s", reason, key, exc)
            raise StorageUnavailable(reason, str(exc)) from exc
        return {
            "exists": True,
            "size": int(head.get("ContentLength", 0)),
            "etag": str(head.get("ETag", "")).strip('"'),
            "encryption": head.get("ServerSideEncryption"),
        }

    def presigned_url(self, key: str, expires: int = 900) -> str:
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires,
            )
        except (BotoCoreError, ClientError) as exc:
            logger.error("Presign failed for key=%s: %s", key, exc)
            raise StorageUnavailable(_classify(exc), str(exc)) from exc

    def download(self, key: str) -> Optional[bytes]:
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
            return response["Body"].read()
        except (BotoCoreError, ClientError) as exc:
            logger.error("S3 download failed for key=%s: %s", key, exc)
            return None

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable(_classify(exc), str(exc)) from exc

    def health(self) -> dict:
        """Readiness probe: can we reach the bucket and do we know who we are?"""
        if not self.bucket:
            return {
                "connected": False,
                "bucket": "",
                "reason": REASON_BUCKET_MISSING,
                "credential_source": "unavailable",
            }
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except (BotoCoreError, ClientError) as exc:
            reason = _classify(exc)
            logger.warning("S3 health check failed (reason=%s): %s", reason, exc)
            return {
                "connected": False,
                "bucket": self.bucket,
                "reason": reason,
                "credential_source": "unknown",
            }

        try:
            identity = boto3.client("sts", region_name=Config.S3_REGION).get_caller_identity()
            arn = identity.get("Arn", "")
            source = "instance-role" if ":assumed-role/" in arn else "provider-chain"
        except (BotoCoreError, ClientError):
            # The bucket is reachable, so storage works; identity lookup is
            # best-effort diagnostic information only.
            source = "unknown"
        return {"connected": True, "bucket": self.bucket, "reason": None, "credential_source": source}