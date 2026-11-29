"""POST /upload — validated, threaded, S3-backed upload with metadata proof."""

import logging
import threading
import time

from flask import Blueprint, jsonify, request

from app.services.s3_service import S3Service, StorageUnavailable
from app.services.node_service import node_service
from app.utils.validators import ValidationError, validate_upload

logger = logging.getLogger(__name__)

upload_bp = Blueprint("upload", __name__)

# Guards the in-process upload counter shared by request threads.
_upload_lock = threading.Lock()
_upload_count = 0


def _count_upload() -> int:
    global _upload_count
    with _upload_lock:
        _upload_count += 1
        return _upload_count


@upload_bp.post("/upload")
def upload_file():
    """Accept multipart form-data under the field name `file`."""
    incoming = request.files.get("file")
    if incoming is None:
        return jsonify({"error": "missing_file", "detail": "Send a multipart field named 'file'."}), 400

    # Measure the payload without trusting Content-Length.
    incoming.stream.seek(0, 2)
    size_bytes = incoming.stream.tell()
    incoming.stream.seek(0)

    try:
        safe_name, content_type = validate_upload(incoming.filename or "", size_bytes)
    except ValidationError as exc:
        return jsonify({"error": "validation_failed", "detail": exc.message}), exc.status_code

    service = S3Service()
    key = service.build_key(safe_name)

    try:
        started = time.time()
        service.upload(incoming.stream, key, content_type)
        proof = service.verify(key)
    except StorageUnavailable as exc:
        logger.error("Upload to S3 failed: %s", exc)
        return jsonify({"error": "storage_unavailable", "detail": "S3 is temporarily unreachable; retry."}), 503

    if proof["size"] != size_bytes:
        return (
            jsonify(
                {
                    "error": "verification_failed",
                    "detail": f"Stored size {proof['size']} does not match uploaded {size_bytes}.",
                }
            ),
            500,
        )

    served_by = node_service.node_id()
    total = _count_upload()
    logger.info("Upload %s verified on %s (%d bytes)", key, served_by, proof["size"])

    return (
        jsonify(
            {
                "status": "uploaded",
                "node": served_by,
                "bucket": service.bucket,
                "object_key": key,
                "original_name": safe_name,
                "content_type": content_type,
                "size_bytes": proof["size"],
                "etag": proof["etag"],
                "encryption": proof.get("encryption"),
                "verified_in_s3": True,
                "verification": "head_object metadata matched content length",
                "elapsed_ms": int((time.time() - started) * 1000),
                "uploads_this_process": total,
                "download_url": service.presigned_url(key),
            }
        ),
        201,
    )


@upload_bp.get("/upload/stats")
def upload_stats():
    with _upload_lock:
        local = _upload_count
    return jsonify({"node": node_service.node_id(), "uploads_this_process": local})