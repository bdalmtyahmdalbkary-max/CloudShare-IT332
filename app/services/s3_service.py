"""Object storage: Amazon S3 (production) and a local mirror (development).

Both backends implement the same small interface, which is what the document
service depends on:

    put_document(fileobj, key, content_type) -> None
    head_document(key) -> {size, etag, encryption, content_type}
    get_document(key) -> bytes
    delete_document(key) -> None
    put_metadata(doc_id, record) / get_metadata(doc_id) / list_metadata()
    delete_metadata(doc_id)
    presigned_url(key, expires, filename, disposition) -> str
    health() -> dict

Production uses :class:`S3Backend`, which passes **no** credentials to boto3:
the EC2 instance profile supplies rotating temporary credentials through the
default provider chain. ``S3_ENDPOINT_URL`` exists only for an S3-compatible
test server and is rejected in production by ``Settings.validate()``.

The local backend is not a mock. It writes the same two object families to disk
under ``instance/storage`` with the same key layout, so the upload → verify →
presign → download path exercised in a development preview is the identical
code path that runs against S3; only the transport changes.
"""

from __future__ import annotations

import hashlib
import json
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

REASON_CONNECTIVITY = "connectivity"
REASON_CREDENTIALS = "no_credentials"
REASON_BUCKET_MISSING = "bucket_missing"
REASON_ACCESS_DENIED = "access_denied"
REASON_NOT_FOUND = "not_found"
REASON_UNKNOWN = "unknown"

_DENIED_CODES = {
    "AccessDenied",
    "AllAccessDisabled",
    "InvalidAccessKeyId",
    "SignatureDoesNotMatch",
    "403",
}
_MISSING_CODES = {"NoSuchBucket", "NoSuchKey", "404", "NotFound"}


class StorageUnavailable(Exception):
    """Object storage cannot serve this request; routes translate it to HTTP 503."""

    def __init__(self, reason: str = REASON_UNKNOWN, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail or reason


class DocumentNotFound(Exception):
    """The requested document id has no stored metadata record."""


def classify(exc: BaseException) -> str:
    """Map a boto/OS exception onto a stable, non-sensitive reason code."""
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        return REASON_CREDENTIALS
    if isinstance(exc, (ConnectTimeoutError, EndpointConnectionError)):
        return REASON_CONNECTIVITY
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in _DENIED_CODES or status == 403:
            return REASON_ACCESS_DENIED
        if code in _MISSING_CODES or status == 404:
            return REASON_NOT_FOUND
        if status is not None and int(status) >= 500:
            return REASON_CONNECTIVITY
        return REASON_UNKNOWN
    if isinstance(exc, BotoCoreError):
        return REASON_CONNECTIVITY
    if isinstance(exc, FileNotFoundError):
        return REASON_NOT_FOUND
    return REASON_UNKNOWN


def new_document_id() -> str:
    return f"doc_{uuid.uuid4().hex[:12]}"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class S3Backend:
    """Real Amazon S3 access through boto3's default credential chain."""

    name = "s3"

    def __init__(self) -> None:
        self.bucket = Config.S3_BUCKET
        try:
            self._client = boto3.client("s3", **self._client_kwargs())
        except Exception as exc:  # noqa: BLE001
            raise StorageUnavailable(classify(exc), f"cannot create S3 client: {exc}") from exc

    @staticmethod
    def _client_kwargs() -> dict:
        """No access key and no secret key are ever passed here."""
        kwargs: dict = {"region_name": Config.S3_REGION}
        if Config.S3_ENDPOINT_URL:
            kwargs["endpoint_url"] = Config.S3_ENDPOINT_URL
        return kwargs

    # --- keys ---

    @staticmethod
    def document_key(doc_id: str, safe_name: str) -> str:
        return f"{Config.DOC_PREFIX}{doc_id}/{safe_name}"

    @staticmethod
    def meta_key(doc_id: str) -> str:
        return f"{Config.META_PREFIX}{doc_id}.json"

    # --- bytes ---

    def put_document(self, file_stream, key: str, content_type: str) -> None:
        if not self.bucket:
            raise StorageUnavailable(REASON_BUCKET_MISSING, "S3_BUCKET is not configured")
        try:
            self._client.upload_fileobj(
                file_stream,
                self.bucket,
                key,
                ExtraArgs={
                    "ContentType": content_type,
                    "ServerSideEncryption": "AES256",
                },
            )
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            logger.error("S3 upload failed (reason=%s) key=%s: %s", reason, key, exc)
            raise StorageUnavailable(reason, str(exc)) from exc

    def head_document(self, key: str) -> dict:
        """Read the object back. This call is the upload proof, not a formality."""
        try:
            head = self._client.head_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            logger.error("S3 head failed (reason=%s) key=%s: %s", reason, key, exc)
            if reason == REASON_NOT_FOUND:
                raise DocumentNotFound(key) from exc
            raise StorageUnavailable(reason, str(exc)) from exc
        return {
            "size": int(head.get("ContentLength", 0)),
            "etag": str(head.get("ETag", "")).strip('"'),
            "encryption": head.get("ServerSideEncryption"),
            "content_type": head.get("ContentType"),
        }

    def get_document(self, key: str) -> bytes:
        try:
            return self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            if reason == REASON_NOT_FOUND:
                raise DocumentNotFound(key) from exc
            raise StorageUnavailable(reason, str(exc)) from exc

    def delete_document(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable(classify(exc), str(exc)) from exc

    # --- metadata ---

    def put_metadata(self, doc_id: str, record: dict) -> None:
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=self.meta_key(doc_id),
                Body=json.dumps(record, ensure_ascii=False).encode("utf-8"),
                ContentType="application/json",
                ServerSideEncryption="AES256",
            )
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            logger.error("Metadata write failed (reason=%s) doc=%s: %s", reason, doc_id, exc)
            raise StorageUnavailable(reason, str(exc)) from exc

    def get_metadata(self, doc_id: str) -> dict:
        try:
            payload = self._client.get_object(
                Bucket=self.bucket, Key=self.meta_key(doc_id)
            )["Body"].read()
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            if reason == REASON_NOT_FOUND:
                raise DocumentNotFound(doc_id) from exc
            raise StorageUnavailable(reason, str(exc)) from exc
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise StorageUnavailable(REASON_UNKNOWN, f"corrupt metadata for {doc_id}") from exc

    def list_metadata(self) -> list[dict]:
        records: list[dict] = []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=Config.META_PREFIX):
                for item in page.get("Contents", []):
                    key = item["Key"]
                    if not key.endswith(".json"):
                        continue
                    try:
                        body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
                        records.append(json.loads(body))
                    except (BotoCoreError, ClientError, json.JSONDecodeError) as exc:
                        # One unreadable record must not hide the rest of the archive.
                        logger.warning("Skipping unreadable metadata %s: %s", key, exc)
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable(classify(exc), str(exc)) from exc
        return records

    def delete_metadata(self, doc_id: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=self.meta_key(doc_id))
        except (BotoCoreError, ClientError) as exc:
            raise StorageUnavailable(classify(exc), str(exc)) from exc

    # --- access ---

    def presigned_url(
        self,
        key: str,
        expires: int = 900,
        filename: Optional[str] = None,
        disposition: str = "inline",
    ) -> str:
        params: dict = {"Bucket": self.bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'{disposition}; filename="{filename}"'
        try:
            return self._client.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=expires
            )
        except (BotoCoreError, ClientError) as exc:
            logger.error("Presign failed for key=%s: %s", key, exc)
            raise StorageUnavailable(classify(exc), str(exc)) from exc

    # --- health ---

    def health(self) -> dict:
        if not self.bucket:
            return {
                "connected": False,
                "backend": self.name,
                "bucket": "",
                "reason": REASON_BUCKET_MISSING,
                "credential_source": "unavailable",
            }
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except (BotoCoreError, ClientError) as exc:
            reason = classify(exc)
            logger.warning("S3 health failed (reason=%s): %s", reason, exc)
            return {
                "connected": False,
                "backend": self.name,
                "bucket": self.bucket,
                "reason": reason,
                "credential_source": "unknown",
            }

        try:
            identity = boto3.client("sts", **self._client_kwargs()).get_caller_identity()
            arn = identity.get("Arn", "")
            source = "instance-role" if ":assumed-role/" in arn else "provider-chain"
        except (BotoCoreError, ClientError):
            source = "unknown"
        return {
            "connected": True,
            "backend": self.name,
            "bucket": self.bucket,
            "reason": None,
            "credential_source": source,
        }


class LocalBackend:
    """Filesystem mirror with the same key layout as the bucket.

    Used automatically when no bucket is configured, which is what makes the
    project runnable on a laptop and in a preview sandbox. It stores real bytes
    and real metadata records, so documents uploaded here are visible to every
    container sharing the directory.
    """

    name = "local"

    def __init__(self, root: str | None = None) -> None:
        self.bucket = "local-cloudstore"
        self.root = root or Config.LOCAL_STORAGE_ROOT
        self._documents = os.path.join(self.root, Config.DOC_PREFIX.strip("/") or "documents")
        self._metadata = os.path.join(self.root, Config.META_PREFIX.strip("/") or "meta")
        os.makedirs(self._documents, exist_ok=True)
        os.makedirs(self._metadata, exist_ok=True)

    @staticmethod
    def document_key(doc_id: str, safe_name: str) -> str:
        return f"{Config.DOC_PREFIX}{doc_id}/{safe_name}"

    @staticmethod
    def meta_key(doc_id: str) -> str:
        return f"{Config.META_PREFIX}{doc_id}.json"

    def _path(self, key: str) -> str:
        """Resolve a bucket key under the storage root, refusing escapes."""
        candidate = os.path.abspath(os.path.join(self.root, key))
        root = os.path.abspath(self.root)
        if not candidate.startswith(root + os.sep):
            raise StorageUnavailable(REASON_ACCESS_DENIED, f"key escapes storage root: {key}")
        return candidate

    def put_document(self, file_stream, key: str, content_type: str) -> None:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, "wb") as handle:
                while True:
                    chunk = file_stream.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc

    def head_document(self, key: str) -> dict:
        path = self._path(key)
        if not os.path.isfile(path):
            raise DocumentNotFound(key)
        digest = hashlib.md5()  # noqa: S324 - matches S3's ETag semantics
        size = 0
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 256), b""):
                digest.update(chunk)
                size += len(chunk)
        return {
            "size": size,
            "etag": digest.hexdigest(),
            "encryption": "AES256" if Config.is_production() else "local-disk",
            "content_type": None,
        }

    def get_document(self, key: str) -> bytes:
        path = self._path(key)
        try:
            with open(path, "rb") as handle:
                return handle.read()
        except FileNotFoundError as exc:
            raise DocumentNotFound(key) from exc
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc

    def delete_document(self, key: str) -> None:
        path = self._path(key)
        try:
            os.remove(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc
        parent = os.path.dirname(path)
        try:
            if not os.listdir(parent):
                os.rmdir(parent)
        except OSError:
            pass

    def put_metadata(self, doc_id: str, record: dict) -> None:
        path = self._path(self.meta_key(doc_id))
        tmp_path = f"{path}.{uuid.uuid4().hex[:6]}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(record, handle, ensure_ascii=False, indent=2)
            # Atomic replace: a reader never sees a half-written record.
            os.replace(tmp_path, path)
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc

    def get_metadata(self, doc_id: str) -> dict:
        path = self._path(self.meta_key(doc_id))
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError as exc:
            raise DocumentNotFound(doc_id) from exc
        except json.JSONDecodeError as exc:
            raise StorageUnavailable(REASON_UNKNOWN, f"corrupt metadata for {doc_id}") from exc
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc

    def list_metadata(self) -> list[dict]:
        records: list[dict] = []
        try:
            names = sorted(os.listdir(self._metadata))
        except FileNotFoundError:
            return records
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self._metadata, name), encoding="utf-8") as handle:
                    records.append(json.load(handle))
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Skipping unreadable metadata %s: %s", name, exc)
        return records

    def delete_metadata(self, doc_id: str) -> None:
        path = self._path(self.meta_key(doc_id))
        try:
            os.remove(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageUnavailable(REASON_CONNECTIVITY, str(exc)) from exc

    def presigned_url(
        self,
        key: str,
        expires: int = 900,
        filename: Optional[str] = None,
        disposition: str = "inline",
    ) -> str:
        """Signed-style local link served by the app itself.

        The digest is derived from the key and the expiry epoch, so the link stops
        working after ``expires`` seconds exactly like an S3 presigned URL. It is
        never issued outside the local backend.
        """
        from flask import url_for

        deadline = int(datetime.now(timezone.utc).timestamp()) + int(expires)
        signature = hashlib.sha256(
            f"{key}:{deadline}:{Config.INTERNAL_TOKEN}".encode()
        ).hexdigest()[:32]
        return url_for(
            "documents.local_object",
            doc_id=key.split("/")[1],
            signature=signature,
            expires=deadline,
            disposition=disposition,
            _external=True,
        )

    def health(self) -> dict:
        writable = os.access(self._documents, os.W_OK)
        return {
            "connected": writable,
            "backend": self.name,
            "bucket": self.bucket,
            "reason": None if writable else REASON_ACCESS_DENIED,
            "credential_source": "filesystem",
            "root": self.root,
        }


_backend = None


def get_storage():
    """Process-wide storage singleton chosen by ``STORAGE_BACKEND``."""
    global _backend
    if _backend is None:
        backend = Config.STORAGE_BACKEND
        # Defence in depth: startup validation already refuses this combination,
        # but a mis-configured process must never write documents to a container
        # filesystem that disappears with the container in production.
        if backend != "s3" and Config.is_production():
            raise StorageUnavailable(
                REASON_UNKNOWN,
                "production requires STORAGE_BACKEND=s3; the local mirror is disabled",
            )
        if backend == "s3":
            _backend = S3Backend()
        else:
            _backend = LocalBackend()
        logger.info("Storage backend: %s", getattr(_backend, "name", "unknown"))
    return _backend


def reset_storage() -> None:
    """Drop the singleton (tests switch backends between cases)."""
    global _backend
    _backend = None


__all__ = [
    "S3Backend",
    "LocalBackend",
    "StorageUnavailable",
    "DocumentNotFound",
    "get_storage",
    "reset_storage",
    "new_document_id",
    "utc_now_iso",
    "classify",
    "REASON_ACCESS_DENIED",
    "REASON_BUCKET_MISSING",
    "REASON_CONNECTIVITY",
    "REASON_CREDENTIALS",
    "REASON_NOT_FOUND",
    "REASON_UNKNOWN",
]