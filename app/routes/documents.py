"""Document API: list, search, detail, access links, delete, local object serving.

Reads always come from object-storage metadata, so a document uploaded through
one node is visible through the other: the containers are replicas of the service,
not two separate archives.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from flask import Blueprint, Response, jsonify, request

from app.config import Config
from app.distributed.node import node_state
from app.services.document_service import document_service
from app.services.s3_service import DocumentNotFound, REASON_ACCESS_DENIED, StorageUnavailable
from app.utils.validators import ValidationError, display_size, validate_document_id

logger = logging.getLogger(__name__)

documents_bp = Blueprint("documents", __name__)


def _not_found(doc_id: str):
    return (
        jsonify(
            {
                "success": False,
                "error": "document_not_found",
                "message": f"No document with id '{doc_id}'.",
            }
        ),
        404,
    )


def _storage_failure(exc: StorageUnavailable, action: str):
    logger.error("%s failed (reason=%s): %s", action, exc.reason, exc.detail)
    status = 403 if exc.reason == REASON_ACCESS_DENIED else 503
    return (
        jsonify(
            {
                "success": False,
                "error": "storage_unavailable" if status == 503 else "storage_forbidden",
                "reason": exc.reason,
                "message": "Object storage is not available for this operation.",
            }
        ),
        status,
    )


def _serialize(record: dict) -> dict:
    return {
        "id": record["id"],
        "name": record.get("name"),
        "filename": record.get("filename"),
        "description": record.get("description"),
        "category": record.get("category"),
        "extension": record.get("extension"),
        "content_type": record.get("content_type"),
        "size_bytes": int(record.get("size_bytes", 0)),
        "size_display": display_size(int(record.get("size_bytes", 0))),
        "uploaded_at": record.get("uploaded_at"),
        "storage": record.get("storage"),
        "uploaded_by_node": record.get("uploaded_by_node"),
    }


@documents_bp.get("/api/documents")
def list_documents():
    """List documents with optional search, category, type and date filters."""
    try:
        records = document_service.list(
            search=request.args.get("q", ""),
            category=request.args.get("category", ""),
            extension=request.args.get("extension", ""),
            date_from=request.args.get("from", ""),
            date_to=request.args.get("to", ""),
        )
    except StorageUnavailable as exc:
        return _storage_failure(exc, "List documents")
    except (ValueError, OSError) as exc:
        logger.error("Invalid filter: %s", exc)
        return (
            jsonify({"success": False, "error": "invalid_filter", "message": "Invalid filter value."}),
            400,
        )

    return jsonify(
        {
            "success": True,
            "count": len(records),
            "documents": [_serialize(record) for record in records],
            "filters": {
                "q": request.args.get("q", ""),
                "category": request.args.get("category", ""),
                "extension": request.args.get("extension", ""),
                "from": request.args.get("from", ""),
                "to": request.args.get("to", ""),
            },
        }
    )


@documents_bp.get("/api/documents/<doc_id>")
def document_detail(doc_id: str):
    try:
        record = document_service.get(doc_id)
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return _not_found(doc_id)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Document detail")

    link = document_service.access_url(doc_id, disposition="inline")
    download = document_service.access_url(doc_id, disposition="attachment")

    return jsonify(
        {
            "success": True,
            "document": {
                **_serialize(record),
                "object_key": record.get("object_key"),
                "bucket": record.get("bucket"),
                "etag": record.get("etag"),
                "encryption": record.get("encryption"),
                "storage_location": f"s3://{record.get('bucket')}/{record.get('object_key')}",
                "url": link["url"],
                "url_available": link["available"],
                "download_url": download["url"],
                "download_url_available": download["available"],
                "link_expires_in_seconds": link["expires_in"],
            },
        }
    )


@documents_bp.get("/api/documents/<doc_id>/link")
def document_link(doc_id: str):
    """Mint a fresh presigned URL. Nothing is cached, so links always expire."""
    disposition = request.args.get("disposition", "inline")
    if disposition not in {"inline", "attachment"}:
        return (
            jsonify(
                {"success": False, "error": "invalid_disposition", "message": "Use inline or attachment."}
            ),
            400,
        )
    try:
        result = document_service.access_url(doc_id, disposition=disposition)
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return _not_found(doc_id)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Presign")

    if not result["available"]:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "link_unavailable",
                    "reason": result["reason"],
                    "message": "The document exists but its link could not be generated.",
                }
            ),
            503,
        )
    return jsonify(
        {
            "success": True,
            "id": doc_id,
            "url": result["url"],
            "expires_in_seconds": result["expires_in"],
            "disposition": disposition,
            "served_by": node_state.node_id(),
        }
    )


@documents_bp.delete("/api/documents/<doc_id>")
def delete_document(doc_id: str):
    try:
        result = document_service.delete(doc_id, node_id=node_state.node_id())
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return _not_found(doc_id)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Delete")

    body = {
        "success": True,
        "message": "Document deleted",
        "id": result["id"],
        "object_removed": result["object_removed"],
        "served_by": node_state.node_id(),
    }
    if not result["object_removed"]:
        body["warning"] = "Metadata removed; an S3 lifecycle rule will clear the object."
    return jsonify(body)


@documents_bp.get("/api/stats")
def stats():
    """Dashboard aggregates, computed from the real archive."""
    try:
        summary = document_service.summary()
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Stats")

    from app.distributed.leader_manager import cluster_view, storage_view

    cluster = cluster_view()
    storage = storage_view()
    return jsonify(
        {
            "success": True,
            "summary": summary,
            "activity": document_service.recent_activity(8),
            "cluster": {
                "node_id": cluster["node_id"],
                "priority": cluster["priority"],
                "role": cluster["role"],
                "leader_id": cluster["leader_id"],
                "leader_priority": cluster["leader_priority"],
                "term": cluster["term"],
                "election_state": cluster["election_state"],
                "alive_members": cluster["alive_members"],
                "total_members": cluster["total_members"],
            },
            "storage_status": storage,
            "served_by": node_state.node_id(),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )


@documents_bp.get("/api/documents/<doc_id>/content")
def local_object(doc_id: str):
    """Serve bytes for the local development backend only.

    With ``STORAGE_BACKEND=s3`` this route refuses outright, because downloads
    must go through the presigned URL — the bucket stays private and no bytes
    ever transit the application.
    """
    if Config.STORAGE_BACKEND == "s3":
        return (
            jsonify(
                {
                    "success": False,
                    "error": "download_via_presigned_url",
                    "message": "In S3 mode, download through the presigned link.",
                }
            ),
            403,
        )
    try:
        validate_document_id(doc_id)
        record = document_service.get(doc_id)
        from app.services.s3_service import get_storage

        payload = get_storage().get_document(record["object_key"])
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return _not_found(doc_id)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Download")

    disposition = "attachment" if request.args.get("disposition") == "attachment" else "inline"
    return Response(
        payload,
        mimetype=record.get("content_type") or "application/octet-stream",
        headers={
            "Content-Disposition": f'{disposition}; filename="{record.get("filename")}"',
            "X-Served-By": node_state.node_id(),
        },
    )


@documents_bp.get("/api/documents/<doc_id>/verify")
def verify_document(doc_id: str):
    """Independent existence proof: re-read the object and compare sizes."""
    try:
        result = document_service.verify_object(doc_id)
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return _not_found(doc_id)
    except StorageUnavailable as exc:
        return _storage_failure(exc, "Verify")
    return jsonify({"success": True, **result, "served_by": node_state.node_id()})