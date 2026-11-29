"""S3 integration.

Credentials are never supplied in code. boto3 walks its default provider chain
and, on EC2, finds the instance profile's rotating temporary credentials.
"""

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import Config

logger = logging.getLogger(__name__)


class StorageUnavailable(Exception):
    """Raised when S3 cannot be reached; routes translate this into HTTP 503."""


class S3Service:
    def __init__(self) -> None:
        # No access_key / secret_key arguments on purpose.
        self._client = boto3.client("s3", region_name=Config.S3_REGION)
        self.bucket = Config.S3_BUCKET

    def build_key(self, safe_name: str) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stem, extension = os.path.splitext(safe_name)
        return f"{Config.S3_PREFIX}{stamp}-{uuid.uuid4().hex[:10]}-{stem[:60]}{extension.lower()}"

    def upload(self, file_stream, key: str, content_type: str) -> str:
        try:
            self._client.upload_fileobj(
                file_stream,
                self.bucket,
                key,
                ExtraArgs={"ContentType": content_type, "ServerSideEncryption": "AES256"},
            )
        except (BotoCoreError, ClientError) as exc:
            logger.error("S3 upload failed for key=%s: %s", key, exc)
            raise StorageUnavailable(str(exc)) from exc
        return key

    def verify(self, key: str) -> dict:
        """Prove the object exists by reading its metadata back from S3."""
        try:
            head = self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            logger.error("S3 verification failed for key=%s: %s", key, code)
            raise StorageUnavailable(f"object not found ({code})") from exc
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
            raise StorageUnavailable(str(exc)) from exc

    def download(self, key: str) -> Optional[bytes]:
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
            return response["Body"].read()
        except ClientError as exc:
            logger.error("S3 download failed for key=%s: %s", key, exc)
            return None

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable(str(exc)) from exc

    def health(self) -> dict:
        try:
            self._client.head_bucket(Bucket=self.bucket)
            identity = boto3.client("sts").get_caller_identity()
            return {
                "connected": True,
                "bucket": self.bucket,
                "credential_source": "instance-role" if ":assumed-role/" in identity.get("Arn", "") else "provider-chain",
            }
        except Exception as exc:  # noqa: BLE001 - health endpoint must not raise
            logger.warning("S3 health check failed: %s", exc)
            return {"connected": False, "bucket": self.bucket, "credential_source": "unavailable"}