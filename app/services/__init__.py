"""Service layer: object storage and document lifecycle."""

from app.services.document_service import DocumentService, document_service

__all__ = ["DocumentService", "document_service"]