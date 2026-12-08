"""Document lifecycle: store, verify, list, search, delete.

The metadata record is the source of truth for listing. It is written *after*
the object has been verified with ``head_object``, so a listed document is
always a stored document. Because both containers read the same bucket, a file
uploaded through one node is immediately visible through the other.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from app.config import Config
from app.services.s3_service import (
    DocumentNotFound,
    StorageUnavailable,
    get_storage,
    new_document_id,
    utc_now_iso,
)
from app.utils.validators import ValidationError, display_size, validate_document_id

logger = logging.getLogger(__name__)


def _storage():
    return get_storage()


def _parse_iso(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class DocumentService:
    # --- write ------------------------------------------------------------

    def create(
        self,
        *,
        file_stream,
        filename: str,
        content_type: str,
        extension: str,
        size_bytes: int,
        name: str = "",
        description: str = "",
        category: str = "",
        node_id: str = "1",
    ) -> dict:
        """Stream to object storage, verify the object, then persist metadata."""
        storage = _storage()
        doc_id = new_document_id()
        object_key = storage.document_key(doc_id, filename)
        resolved_category = category if category in Config.CATEGORIES else "Other"

        storage.put_document(file_stream, object_key, content_type)

        # Verification is part of the transaction: an upload that cannot be read
        # back is not reported as successful.
        head = storage.head_document(object_key)
        if int(head["size"]) != int(size_bytes):
            try:
                storage.delete_document(object_key)
            except StorageUnavailable:
                logger.warning("Could not roll back truncated object %s", object_key)
            raise StorageUnavailable(
                "unknown",
                f"stored size {head['size']} != uploaded size {size_bytes}",
            )

        record = {
            "id": doc_id,
            "name": name.strip() or filename,
            "filename": filename,
            "extension": extension,
            "content_type": content_type,
            "size_bytes": int(size_bytes),
            "uploaded_at": utc_now_iso(),
            "object_key": object_key,
            "bucket": storage.bucket,
            "storage": "s3" if storage.name == "s3" else "local",
            "etag": head["etag"],
            "encryption": head.get("encryption") or "AES256",
            "description": description.strip(),
            "category": resolved_category,
            "uploaded_by_node": str(node_id),
        }
        storage.put_metadata(doc_id, record)
        logger.info(
            "Stored %s (%s) as %s on node %s",
            filename,
            display_size(size_bytes),
            doc_id,
            node_id,
        )
        return record

    def delete(self, doc_id: str, node_id: str = "1") -> dict:
        validate_document_id(doc_id)
        storage = _storage()
        record = storage.get_metadata(doc_id)

        object_removed = True
        try:
            storage.delete_document(record["object_key"])
        except StorageUnavailable as exc:
            # Still remove the metadata: a document listed without an object is
            # worse than an orphaned object, which a lifecycle rule can clear.
            object_removed = False
            logger.warning("Object delete failed for %s: %s", doc_id, exc.detail)

        storage.delete_metadata(doc_id)
        logger.info("Deleted %s on node %s (object_removed=%s)", doc_id, node_id, object_removed)
        return {"id": doc_id, "object_removed": object_removed}

    # --- read -------------------------------------------------------------

    def get(self, doc_id: str) -> dict:
        validate_document_id(doc_id)
        return _storage().get_metadata(doc_id)

    def list(
        self,
        *,
        search: str = "",
        category: str = "",
        extension: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> list[dict]:
        records = _storage().list_metadata()
        term = (search or "").strip().lower()
        start = _parse_iso(date_from)
        end = _parse_iso(date_to)

        result: list[dict] = []
        for record in records:
            if term:
                haystack = " ".join(
                    str(record.get(field, ""))
                    for field in ("name", "filename", "description", "category", "id")
                ).lower()
                if term not in haystack:
                    continue
            if category and record.get("category") != category:
                continue
            if extension and str(record.get("extension", "")).lower() != extension.lower():
                continue

            uploaded = _parse_iso(str(record.get("uploaded_at", "")))
            if start and (uploaded is None or uploaded < start):
                continue
            if end and (uploaded is None or uploaded > end):
                continue
            result.append(record)

        result.sort(key=lambda item: str(item.get("uploaded_at", "")), reverse=True)
        return result

    def summary(self) -> dict:
        """Dashboard aggregates computed from the archive, never hardcoded."""
        records = _storage().list_metadata()
        total_bytes = sum(int(record.get("size_bytes", 0)) for record in records)
        categories = Counter(str(record.get("category") or "Other") for record in records)
        extensions = Counter(str(record.get("extension") or "").lstrip(".").upper() for record in records)

        today = datetime.now(timezone.utc).date()
        today_count = 0
        for record in records:
            uploaded = _parse_iso(str(record.get("uploaded_at", "")))
            if uploaded and uploaded.date() == today:
                today_count += 1

        largest = max(records, key=lambda item: int(item.get("size_bytes", 0)), default=None)

        return {
            "total_documents": len(records),
            "total_bytes": total_bytes,
            "total_display": display_size(total_bytes),
            "uploaded_today": today_count,
            "categories": {name: categories.get(name, 0) for name in Config.CATEGORIES},
            "extensions": dict(extensions.most_common(6)),
            "largest_document": (
                {
                    "id": largest["id"],
                    "filename": largest.get("filename"),
                    "size_bytes": int(largest.get("size_bytes", 0)),
                    "size_display": display_size(int(largest.get("size_bytes", 0))),
                }
                if largest
                else None
            ),
            "storage_limit_mb": Config.MAX_UPLOAD_MB,
            "bucket": _storage().bucket,
            "backend": _storage().name,
        }

    def recent_activity(self, limit: int = 8) -> list[dict]:
        records = self.list()
        return [
            {
                "id": record["id"],
                "filename": record.get("filename"),
                "category": record.get("category"),
                "size_bytes": int(record.get("size_bytes", 0)),
                "size_display": display_size(int(record.get("size_bytes", 0))),
                "uploaded_at": record.get("uploaded_at"),
                "uploaded_by_node": record.get("uploaded_by_node"),
            }
            for record in records[: max(1, min(limit, 50))]
        ]

    # --- access -----------------------------------------------------------

    def access_url(
        self,
        doc_id: str,
        *,
        disposition: str = "inline",
        expires: Optional[int] = None,
    ) -> dict:
        """Mint a short-lived URL. Nothing is stored, so links always expire."""
        record = self.get(doc_id)
        ttl = int(expires or Config.PRESIGN_EXPIRY)
        try:
            url = _storage().presigned_url(
                record["object_key"],
                expires=ttl,
                filename=record.get("filename"),
                disposition=disposition,
            )
        except StorageUnavailable as exc:
            logger.warning("Presign failed for %s: %s", doc_id, exc.detail)
            return {"url": None, "available": False, "reason": exc.reason, "expires_in": ttl, "document": record}
        return {"url": url, "available": True, "reason": None, "expires_in": ttl, "document": record}

    def verify_object(self, doc_id: str) -> dict:
        """Independent proof: re-read the object from storage and compare sizes."""
        record = self.get(doc_id)
        head = _storage().head_document(record["object_key"])
        return {
            "document_id": doc_id,
            "bucket": record.get("bucket"),
            "object_key": record["object_key"],
            "size_bytes": head["size"],
            "metadata_size_bytes": int(record.get("size_bytes", 0)),
            "size_matches": head["size"] == int(record.get("size_bytes", 0)),
            "etag": head["etag"],
            "encryption": head.get("encryption"),
            "storage_location": f"s3://{record.get('bucket')}/{record['object_key']}",
            "verified_at": utc_now_iso(),
        }

    def seed_if_empty(self, node_id: str = "1") -> int:
        """Write a few genuine small objects into an empty archive.

        Real bytes, real metadata, real presigned links: nothing here is a mock.
        It never runs when documents already exist, so it cannot overwrite data.
        """
        if self.list():
            return 0

        samples = [
            (
                "quarterly-report-q4.txt",
                "Reports",
                "Quarterly infrastructure report for the CloudStore demo archive.",
            ),
            (
                "vendor-agreement-2026.md",
                "Contracts",
                "Sample vendor agreement stored to demonstrate S3-backed metadata.",
            ),
            (
                "invoice-2026-0142.csv",
                "Invoices",
                "id,description,amount\n1,Cloud storage,42.00\n2,Compute,18.50\n",
            ),
        ]
        created = 0
        for filename, category, body in samples:
            import io

            payload = body.encode("utf-8")
            extension = f".{filename.rsplit('.', 1)[-1]}"
            content_type = {
                ".txt": "text/plain",
                ".md": "text/markdown",
                ".csv": "text/csv",
            }.get(extension, "application/octet-stream")
            self.create(
                file_stream=io.BytesIO(payload),
                filename=filename,
                content_type=content_type,
                extension=extension,
                size_bytes=len(payload),
                name=filename,
                description="Demonstration document with real bytes in object storage.",
                category=category,
                node_id=node_id,
            )
            created += 1
        return created


document_service = DocumentService()

__all__ = ["DocumentService", "document_service", "DocumentNotFound", "ValidationError"]