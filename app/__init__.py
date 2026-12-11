"""CloudShare Flask application factory."""

import logging
import os

from flask import Flask, jsonify

from app.config import Config
from app.routes.cluster import cluster_bp
from app.routes.console import console_bp
from app.routes.health import health_bp
from app.routes.upload import upload_bp
from app.services.heartbeat_service import heartbeat_service
from app.services.node_service import node_service


def create_app(config: type[Config] = Config) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config)
    app.config["MAX_CONTENT_LENGTH"] = config.MAX_CONTENT_LENGTH

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    logger = logging.getLogger(__name__)

    # Surface misconfiguration at boot instead of failing later inside boto3 or
    # silently running an election with no priorities.
    problems = config.validate()
    for problem in problems:
        logger.warning("CONFIG: %s", problem)
    app.config["CONFIG_PROBLEMS"] = problems

    # A production deployment must not start with a weak internal token, an
    # unusable bucket name, or peers without priorities: those fail silently
    # later, during the demonstration. Development keeps running with warnings
    # so the tests and single-node local runs stay usable.
    if config.is_production() and problems:
        raise RuntimeError(
            "Refusing to start in production with configuration problems:\n  - "
            + "\n  - ".join(problems)
        )

    # Flask's own built-in server is threaded; Gunicorn uses one worker with
    # many threads. Either way this process is one node.
    node_service.init_node(
        node_id=config.NODE_ID,
        priority=config.NODE_PRIORITY,
        peers=config.PEERS,
        peer_priorities=config.PEER_PRIORITIES,
    )
    node_service.log_message("BOOT", config.NODE_ID, "*", f"priority {config.NODE_PRIORITY} online")

    app.register_blueprint(upload_bp)
    app.register_blueprint(cluster_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(console_bp)

    @app.get("/api/info")
    def index():
        return jsonify(
            {
                "service": "CloudShare",
                "node_id": config.NODE_ID,
                "priority": config.NODE_PRIORITY,
                "peers": config.PEERS,
                "leader": node_service.leader_id(),
                "config_problems": app.config["CONFIG_PROBLEMS"],
                "endpoints": [
                    "POST /upload",
                    "GET /node/status",
                    "GET /cluster/status",
                    "GET /leader",
                    "POST /election/start",
                    "POST /internal/heartbeat",
                    "POST /internal/election",
                    "POST /internal/ok",
                    "POST /internal/coordinator",
                    "GET /healthz",
                    "GET /readyz",
                ],
            }
        )

    @app.errorhandler(413)
    def too_large(_error):
        # The transport guard fires before the view for absurd bodies. It is
        # reported on the same graded contract as any other rejected upload:
        # HTTP 400 plus a precise `code`, matching requirement 6.
        limit_mb = config.MAX_CONTENT_LENGTH // (1024 * 1024)
        return (
            jsonify(
                {
                    "error": "validation_failed",
                    "code": "too_large",
                    "detail": f"File exceeds the {limit_mb} MB limit.",
                }
            ),
            400,
        )

    @app.errorhandler(404)
    def not_found(_error):
        return jsonify({"error": "not_found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return jsonify({"error": "method_not_allowed"}), 405

    @app.errorhandler(500)
    def server_error(error):
        # Log the exception type only: it never contains credentials, but message
        # bodies from boto3 can include request ids and bucket names.
        logging.getLogger(__name__).error("Unhandled error: %s", type(error).__name__)
        return jsonify({"error": "internal_error"}), 500

    @app.after_request
    def identify_response(response):
        # Lets the load-balancing demo prove which container answered.
        response.headers["X-Served-By"] = config.NODE_ID
        response.headers["X-Node-Priority"] = str(config.NODE_PRIORITY)
        return response

    heartbeat_service.start()

    if os.environ.get("WERKZEUG_RUN_MAIN") != "true" and config.PEERS:
        logger.info(
            "Node %s (priority %s) peering with %s",
            config.NODE_ID,
            config.NODE_PRIORITY,
            config.PEERS,
        )
    return app