# CloudShare — threaded Gunicorn image for one Flask node.
#
# IMPORTANT: exactly one Gunicorn *worker* per container.
# The election state (node id, term, leader, heartbeat clock) lives in process
# memory. With 2+ workers each worker would hold a different view and the same
# container would answer with different leaders on consecutive requests — a fake
# cluster. Concurrency is therefore provided by threads inside one worker, which
# is also what "multithreading" in the assignment asks for.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NODE_PORT=5000 \
    WEB_THREADS=16

WORKDIR /srv/cloudshare

# curl is required by the container health check.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The whole package travels, templates and static assets included: the console is
# served by this same process, so a missing static file would silently produce an
# unstyled page on the instance with no build step to catch it.
COPY app ./app
COPY wsgi.py .

# Never run as root inside the container.
RUN useradd --create-home --uid 10001 cloudshare \
    && chown -R cloudshare:cloudshare /srv/cloudshare
USER cloudshare

EXPOSE 5000

# One process, many threads: a slow S3 PUT occupies one thread while other
# uploads continue, and all threads share one election state.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${NODE_PORT} --workers 1 --threads ${WEB_THREADS} --timeout 60 --access-logfile - --error-logfile - wsgi:app"]

HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:5000/healthz || exit 1