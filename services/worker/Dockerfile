FROM python:3.11-slim

ARG GIT_SHA=dev
ARG BUILD_TIME=unknown

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERVICE_BUILD_SHA=${GIT_SHA} \
    SERVICE_BUILD_TIME=${BUILD_TIME}

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends build-essential curl && \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY services ./services
COPY configs ./configs
COPY alembic ./alembic

RUN pip install --upgrade pip && \
    pip install .

HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD pgrep -f "services.worker.main" || exit 1

CMD ["python", "-m", "services.worker.main"]
