# syntax=docker/dockerfile:1
# Two images from one file:  docker build --target backend .  /  --target frontend .
ARG PYTHON_IMAGE=python:3.13-slim-trixie

FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app app

# ------------------------------------------------------------------ dependencies
FROM base AS backend-deps
COPY backend/requirements-runtime.txt backend/constraints.txt /tmp/req/
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --only-binary=:all: \
        -r /tmp/req/requirements-runtime.txt -c /tmp/req/constraints.txt

FROM base AS frontend-deps
COPY frontend/requirements-runtime.txt backend/constraints.txt /tmp/req/
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --only-binary=:all: \
        -r /tmp/req/requirements-runtime.txt -c /tmp/req/constraints.txt

# --------------------------------------------------------------------------- API
# The repository layout is kept: the code locates files relative to the project root.
FROM base AS backend
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/backend \
    APP_ENV=production
COPY --from=backend-deps /opt/venv /opt/venv
WORKDIR /app
COPY backend/app backend/app
COPY backend/alembic backend/alembic
COPY backend/alembic.ini backend/
COPY scripts/migrate.py scripts/setup_checkpointer.py scripts/manage_users.py \
     scripts/seed_database.py scripts/ingest_documents.py scripts/
COPY knowledge_base/sample_documents knowledge_base/sample_documents
# Uploaded documents: a volume is mounted here and takes this ownership.
RUN install -d -o app -g app knowledge_base/uploads
WORKDIR /app/backend
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/ready', timeout=4)"]
# One worker: rate limits and conversation locks live in this process's memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--no-access-log", "--proxy-headers", "--timeout-graceful-shutdown", "30"]

# ---------------------------------------------------------------------- frontend
FROM base AS frontend
ENV PATH=/opt/venv/bin:$PATH \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none
COPY --from=frontend-deps /opt/venv /opt/venv
WORKDIR /app/frontend
COPY frontend/app.py frontend/config.py frontend/navigation.py ./
COPY frontend/api api
COPY frontend/auth auth
COPY frontend/components components
COPY frontend/styles styles
COPY frontend/utils utils
COPY frontend/views views
COPY frontend/.streamlit/config.toml .streamlit/config.toml
USER app
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"]
CMD ["streamlit", "run", "app.py"]
