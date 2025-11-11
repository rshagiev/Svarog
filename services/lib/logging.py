from __future__ import annotations

import logging
import os
from typing import Any

import structlog

_LOGGER_CONFIGURED = False


def configure_logging() -> None:
    global _LOGGER_CONFIGURED
    if _LOGGER_CONFIGURED:
        return

    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.stdlib.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )
    _LOGGER_CONFIGURED = True


def get_logger(service_name: str | None = None, **context: Any) -> structlog.stdlib.BoundLogger:
    configure_logging()
    base_logger = structlog.get_logger().bind(
        service=service_name or os.getenv("SERVICE_NAME", "service"),
        stage=os.getenv("STAGE", "local"),
    )
    if context:
        base_logger = base_logger.bind(**context)
    return base_logger
