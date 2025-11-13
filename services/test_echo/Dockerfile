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

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD curl -f http://localhost:8080/healthz || exit 1

CMD ["uvicorn", "services.test_echo.main:app", "--host", "0.0.0.0", "--port", "8080"]
