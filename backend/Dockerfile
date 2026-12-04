FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VIRALCUT_APP_DATA_DIR=/data/app \
    VIRALCUT_CACHE_DIR=/data/cache \
    VIRALCUT_TEMP_DIR=/data/tmp \
    VIRALCUT_LOG_DIR=/data/logs \
    VIRALCUT_PROJECTS_DIR=/data/projects \
    VIRALCUT_EXPORTS_DIR=/data/exports \
    VIRALCUT_DATABASE_URL=sqlite:////data/app/viralcut.db \
    VIRALCUT_ENVIRONMENT=production \
    VIRALCUT_WORKER_ENABLED=true

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    libgl1 \
    libglib2.0-0 \
    fontconfig \
    fonts-dejavu-core \
    fonts-liberation \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip && \
    pip install ".[vision]" scenedetect

RUN mkdir -p /data/app /data/cache /data/tmp /data/logs /data/projects /data/exports

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/v1/health || exit 1

CMD ["sh", "-c", "uvicorn viralcut.api.app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
