FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    NODE_PORT=5000

WORKDIR /app

# curl is needed by the container HEALTHCHECK below.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Unprivileged runtime user. The local storage mirror lives under /app/instance,
# which this user owns.
RUN useradd --create-home --uid 10001 cloudstore
COPY --chown=cloudstore:cloudstore . .
RUN mkdir -p /app/instance/storage && chown -R cloudstore:cloudstore /app/instance

USER cloudstore

EXPOSE 5000

# One worker, many threads. Leader-election state is process-local, so a second
# worker would hold a contradicting view of the cluster.
CMD ["gunicorn", "--workers", "1", "--threads", "16", "--bind", "0.0.0.0:5000", \
     "--access-logfile", "-", "--error-logfile", "-", "--timeout", "60", "run:app"]

HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:5000/api/health || exit 1