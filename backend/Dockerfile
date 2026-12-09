# backend/Dockerfile — BACKEND image for the Decision-Making Resolution Agent.
# Author: Kritarth Keshari
#
# The Flask API only, served by gunicorn as a non-root user. The React UI is a
# separate image (frontend/Dockerfile, nginx) that forwards /api to this one,
# so the two can be built, released and scaled independently.
#
# Build context is this folder:
#   docker build -t resolution-backend ./backend
#   docker compose up -d --build          # full stack: frontend + backend + Postgres + Redis

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Listen on all interfaces inside the container.
    HOST=0.0.0.0 \
    PORT=5000 \
    # Containers log to stdout (`docker logs`), not to a file.
    LOG_FILE=off

WORKDIR /app

# Python deps first (cached layer: only re-runs when requirements change).
COPY requirements.txt .
RUN pip install -r requirements.txt gunicorn

# Application code + DB schema/seed files (used by the `migrate` job).
COPY *.py ./
COPY db/ ./db/

# Run as an unprivileged user, never root.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 5000

# Docker marks the container unhealthy if the API stops answering.
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"5000\")}/api/meta', timeout=4)" || exit 1

# gunicorn with threaded workers: the NDJSON /api/resolve stream for one
# request must not block others. Long timeout because a live agent run can
# take a while. Tunable via GUNICORN_CMD_ARGS without rebuilding.
CMD ["sh", "-c", "exec gunicorn app:app --bind ${HOST}:${PORT} --worker-class gthread --workers ${WEB_WORKERS:-2} --threads ${WEB_THREADS:-8} --timeout 120 --access-logfile -"]
