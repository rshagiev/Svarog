from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from structlog.stdlib import BoundLogger

from .logging import get_logger


def create_basic_app(service_name: str) -> tuple[FastAPI, BoundLogger]:
    app = FastAPI(title=f"Svarok {service_name.title()}", version="0.1.0")
    logger = get_logger(service_name)

    @app.get("/health")
    async def health() -> dict[str, str]:  # pragma: no cover - trivial
        return {"status": "ok", "service": service_name}

    @app.get("/metrics")
    def metrics() -> Response:  # pragma: no cover - trivial
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app, logger
