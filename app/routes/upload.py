"""Upload endpoints: the official ``POST /upload`` and the UI alias ``POST /api/upload``.

Both run exactly the same pipeline — validate, stream to storage, read the object
back, write the metadata record — so a document uploaded through either path is
identical in the bucket and visible from both nodes. They differ only in their
HTTP contract, deliberately:

* ``POST /upload``      is the endpoint named by the assignment. It returns
  ``200`` on success and ``400`` for *any* invalid request (missing file, wrong
  extension, empty file, oversized file), with a precise ``code`` field so the
  caller still knows what failed.
* ``POST /api/upload``  is what the web interface calls. It keeps precise REST
  semantics (``201`` created, ``413`` too large, ``415`` unsupported type).

The upload is complete when the object is verified in storage and its metadata
record is written. Everything after that (the presigned link) is best-effort: a
failure there must not turn a stored document into an error, or the user would
upload the same file twice.
"""

from __future__ import annotations

import logging
import time

from flask import Blueprint, jsonify, request

from app.distributed.node import node_state
from app.services.document_service import document_service
from app.services.s3_service import (
    REASON_ACCESS_DENIED,
    REASON_BUCKET_MISSING,
    REASON_CONNECTIVITY,
    REASON_CREDENTIALS,
    DocumentNotFound,
    StorageUnavailable,
)
from app.utils.validators import ValidationError, matches_declared_type, validate_upload

logger = logging.getLogger(__name__)

upload_bp = Blueprint("upload", __name__)

STORAGE_MESSAGES = {
    REASON_CONNECTIVITY: "Object storage is temporarily unreachable; retry shortly.",
    REASON_CREDENTIALS: "The service could not obtain AWS credentials; check the EC2 instance role.",
    REASON_BUCKET_MISSING: "The configured storage bucket is not available; check S3_BUCKET.",
    REASON_ACCESS_DENIED: "The instance role is not allowed to use this bucket; check the IAM policy.",
}

_TESSERACT_HINT = "Reminder: this flow stores bytes; it does not index file contents."


def _measure(incoming) -> int:
    """Return the payload's byte count without trusting Content-Length."""
    incoming.stream.seek(0, 2)
    size_bytes = incoming.stream.tell()
    incoming.stream.seek(0)
    return size_bytes


def _storage_failure(exc: StorageUnavailable, action: str):
    logger.error("%s failed (reason=%s): %s", action, exc.reason, exc.detail)
    return (
        jsonify(
            {
                "success": False,
                "error": "storage_unavailable",
                "reason": exc.reason,
                "message": STORAGE_MESSAGES.get(
                    exc.reason, "Object storage is temporarily unavailable; retry."
                ),
            }
        ),
        503,
    )


def _validation_failure(exc: ValidationError, official_contract: bool):
    """Return 400 on /upload, the precise 400/413/415 on /api/upload.

    ``code`` keeps the validator's specific reason (empty_file, file_too_large,
    unsupported_file_type, …) even when the official endpoint normalises the HTTP
    status to 400, so the caller still learns exactly what failed.
    """
    status = 400 if official_contract else exc.status_code
    return (
        jsonify(
            {
                "success": False,
                "error": "validation_failed",
                "code": exc.code,
                "message": exc.message,
            }
        ),
        status,
    )


def _safe_link(doc_id: str) -> dict:
    try:
        return document_service.access_url(doc_id, disposition="inline")
    except Exception as exc:  # noqa: BLE001 - the bytes are already stored
        logger.warning("Could not mint a link for %s: %s", doc_id, exc)
        return {"url": None, "available": False, "reason": "unknown", "expires_in": 0}


def _store(official_contract: bool):
    incoming = request.files.get("file")
    if incoming is None:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "missing_file",
                    "code": "missing_file",
                    "message": "Send a multipart form field named 'file'.",
                }
            ),
            400,
        )

    size_bytes = _measure(incoming)

    try:
        safe_name, content_type, extension = validate_upload(incoming.filename or "", size_bytes)
    except ValidationError as exc:
        logger.info("Rejected upload '%s': %s", incoming.filename, exc.message)
        return _validation_failure(exc, official_contract)

    if not matches_declared_type(safe_name, incoming.mimetype):
        logger.info(
            "Rejected upload '%s': declared type %s does not match %s",
            safe_name,
            incoming.mimetype,
            extension,
        )
        return _validation_failure(
            ValidationError(
                f"The declared content type '{incoming.mimetype}' does not match the "
                f"{extension} extension.",
                415,
                "mime_mismatch",
            ),
            official_contract,
        )

    started = time.time()
    try:
        record = document_service.create(
            file_stream=incoming.stream,
            filename=safe_name,
            content_type=content_type,
            extension=extension,
            size_bytes=size_bytes,
            name=request.form.get("name", ""),
            description=request.form.get("description", ""),
            category=request.form.get("category", ""),
            node_id=node_state.node_id(),
        )
    except ValidationError as exc:
        return _validation_failure(exc, official_contract)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Upload")
    except DocumentNotFound as exc:
        logger.error("Verification lost the object mid-upload: %s", exc)
        return (
            jsonify(
                {
                    "success": False,
                    "error": "verification_failed",
                    "message": "The stored object could not be verified.",
                }
            ),
            500,
        )

    node_state.count_upload()
    link = _safe_link(record["id"])
    elapsed_ms = int((time.time() - started) * 1000)

    body = {
        "success": True,
        "message": "Document uploaded successfully",
        # The assignment requires the link in the upload response; surfaced at the
        # top level and inside the document record.
        "url": link["url"],
        "url_available": link["available"],
        "document": {
            "id": record["id"],
            "name": record["name"],
            "filename": record["filename"],
            "extension": record["extension"],
            "size_bytes": record["size_bytes"],
            "uploaded_at": record["uploaded_at"],
            "category": record["category"],
            "object_key": record["object_key"],
            "bucket": record["bucket"],
            "storage": record["storage"],
            "etag": record["etag"],
            "encryption": record["encryption"],
            "uploaded_by_node": record["uploaded_by_node"],
            "url": link["url"],
            "url_available": link["available"],
            # after_request sets the header; echoing it keeps the JSON
            # self-contained for scripts that only read the body.
            "served_by": node_state.node_id(),
        },
        "verification": "head_object confirmed the stored object matches the uploaded byte count",
        "elapsed_ms": elapsed_ms,
        "note": _TESSERACT_HINT,
    }
    if not link["available"]:
        body["warning"] = "Document stored, but the access link could not be generated yet."

    logger.info(
        "Uploaded %s (%s bytes) as %s on node %s via %s",
        record["filename"],
        record["size_bytes"],
        record["id"],
        node_state.node_id(),
        request.path,
    )
    return jsonify(body), 200 if official_contract else 201


@upload_bp.post("/upload")
def upload_official():
    """Official endpoint required by the assignment: 200 on success, 400 on bad input."""
    return _store(official_contract=True)


@upload_bp.post("/api/upload")
def upload_document():
    """UI endpoint; accepts the same multipart field and returns 201."""
    return _store(official_contract=False)