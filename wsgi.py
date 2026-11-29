"""Gunicorn entrypoint."""

from app import create_app

app = create_app()

if __name__ == "__main__":
    # Local debugging only; production runs through gunicorn (see Dockerfile).
    app.run(host="0.0.0.0", port=5000, threaded=True)