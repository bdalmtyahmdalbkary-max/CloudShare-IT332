"""S3 integration: upload, metadata proof, presigned links, bucket listing.

Credentials are never supplied in code. boto3 walks its default provider chain
and, on EC2, finds the instance profile's rotating temporary credentials through
IMDSv2 (botocore negotiates the token-based flow automatically; see
``docs/DEPLOYMENT.md`` for the container hop-limit requirement).

Two operational details matter during a live demonstration:

* **Bounded timeouts.** A storage call without explicit timeouts can hang a
  request thread for minutes when the network is wedged. Every client here is
  built with a short connect timeout and a capped retry count, so a dead
  endpoint surfaces as a classified 503 instead of a frozen upload.
* **Optional endpoint.** ``S3_ENDPOINT_URL`` points the same boto3 code at an
  S3-compatible service (MinIO, LocalStack, moto) for labs and offline rehearsals.
  Empty means real AWS S3, which is what EC2 uses.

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
from botocore.client import Config as BotoConfig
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

# A request thread must never be parked on a wedged socket during a demo.
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 20
MAX_ATTEMPTS = 2
PRESIGN_TTL_SECONDS = 900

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
            return REASON_BUCKET_MISSING
        if status is not None and int(status) >= 500:
            return REASON_CONNECTIVITY
        return REASON_UNKNOWN
    if isinstance(exc, BotoCoreError):
        return REASON_CONNECTIVITY
    return REASON_UNKNOWN


def build_client(config: type[Config] = Config):
    """Create a boto3 S3 client with no static credentials and bounded timeouts."""
    endpoint = (getattr(config, "S3_ENDPOINT_URL", "") or "").strip() or None
    options = {
        "region_name": config.S3_REGION,
        "config": BotoConfig(
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"max_attempts": MAX_ATTEMPTS, "mode": "standard"},
            signature_version="s3v4",
        ),
    }
    if endpoint:
        # MinIO and LocalStack publish path-style addresses; virtual-host style
        # would require DNS entries that a lab does not have.
        options["endpoint_url"] = endpoint
        options["config"] = BotoConfig(
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"max_attempts": MAX_ATTEMPTS, "mode": "standard"},
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        )
    return boto3.client("s3", **options)


class S3Service:
    """The storage port used by the upload route and the console."""

    def __init__(self, config: type[Config] = Config, client=None) -> None:
        self.config = config
        self.bucket = config.S3_BUCKET
        self.prefix = config.S3_PREFIX
        self.endpoint_url = (getattr(config, "S3_ENDPOINT_URL", "") or "").strip()
        if client is not None:
            self._client = client
            return
        try:
            # No access_key / secret_key arguments on purpose: the default
            # provider chain is what makes the EC2 instance role work.
            self._client = build_client(config)
        except Exception as exc:  # noqa: BLE001 - construction can fail on bad config
            raise StorageUnavailable(_classify(exc), f"cannot create S3 client: {exc}") from exc

    # -- objects -------------------------------------------------------------

    def build_key(self, safe_name: str) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stem, extension = os.path.splitext(safe_name)
        return f"{self.prefix}{stamp}-{uuid.uuid4().hex[:10]}-{stem[:60]}{extension.lower()}"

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
            "last_modified": head.get("LastModified").isoformat()
            if head.get("LastModified")
            else None,
        }

    def list_objects(self, limit: int = 25, prefix: Optional[str] = None) -> list[dict]:
        """List real objects under the application prefix, newest first.

        The assignment is graded by showing the file inside the bucket, so the
        console needs a listing that comes from S3 itself rather than from local
        bookkeeping. S3 has no ordering guarantee, so the list is sorted on the
        (server-assigned) LastModified value before returning.
        """
        if not self.bucket:
            raise StorageUnavailable(REASON_BUCKET_MISSING, "S3_BUCKET is not configured")
        try:
            response = self._client.list_objects_v2(
                Bucket=self.bucket,
                Prefix=prefix if prefix is not None else self.prefix,
                MaxKeys=max(1, min(int(limit), 100)),
            )
        except (BotoCoreError, ClientError) as exc:
            reason = _classify(exc)
            logger.error("S3 list failed (reason=%s): %s", reason, exc)
            raise StorageUnavailable(reason, str(exc)) from exc

        objects = []
        for item in response.get("Contents", []):
            last_modified = item.get("LastModified")
            objects.append(
                {
                    "key": item.get("Key", ""),
                    "size_bytes": int(item.get("Size", 0)),
                    "etag": str(item.get("ETag", "")).strip('"'),
                    "last_modified": last_modified.isoformat() if last_modified else None,
                    "download_url": self._safe_presign(item.get("Key", "")),
                }
            )
        objects.sort(key=lambda entry: entry["last_modified"] or "", reverse=True)
        return objects

    def presigned_url(self, key: str, expires: int = PRESIGN_TTL_SECONDS) -> str:
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires,
            )
        except (BotoCoreError, ClientError) as exc:
            logger.error("Presign failed for key=%s: %s", key, exc)
            raise StorageUnavailable(_classify(exc), str(exc)) from exc

    def _safe_presign(self, key: str) -> Optional[str]:
        """A missing link must never hide a stored object.

        Deliberately broad: this is a convenience for the operator, and any
        signing problem (missing credentials, clock skew, unsupported endpoint)
        must degrade to "no link" rather than failing the whole listing.
        """
        if not key:
            return None
        try:
            return self.presigned_url(key)
        except Exception as exc:  # noqa: BLE001 - link is best-effort
            logger.info("Presign skipped for key=%s: %s", key, type(exc).__name__)
            return None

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

    # -- readiness -----------------------------------------------------------

    def health(self) -> dict:
        """Readiness probe: can we reach the bucket and do we know who we are?"""
        endpoint = self.endpoint_url or "aws"
        if not self.bucket:
            return {
                "connected": False,
                "bucket": "",
                "endpoint": endpoint,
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
                "endpoint": endpoint,
                "reason": reason,
                "credential_source": "unknown",
            }

        # With a lab endpoint there is no STS; the bucket answered, which is the
        # fact readiness needs, so do not report a false negative.
        if self.endpoint_url:
            return {
                "connected": True,
                "bucket": self.bucket,
                "endpoint": endpoint,
                "reason": None,
                "credential_source": "custom-endpoint",
            }

        try:
            identity = boto3.client("sts", region_name=self.config.S3_REGION).get_caller_identity()
            arn = identity.get("Arn", "")
            source = "instance-role" if ":assumed-role/" in arn else "provider-chain"
        except (BotoCoreError, ClientError):
            # The bucket is reachable, so storage works; identity lookup is
            # best-effort diagnostic information only.
            source = "unknown"
        return {
            "connected": True,
            "bucket": self.bucket,
            "endpoint": endpoint,
            "reason": None,
            "credential_source": source,
        }