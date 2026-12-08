"""Route blueprints for CloudStore."""

from app.routes.documents import documents_bp
from app.routes.monitoring import monitoring_bp
from app.routes.upload import upload_bp

__all__ = ["upload_bp", "documents_bp", "monitoring_bp"]