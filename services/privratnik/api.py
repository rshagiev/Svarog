from __future__ import annotations

from services.lib.app_factory import create_basic_app

app, logger = create_basic_app("privratnik")


@app.get("/info")
async def info() -> dict[str, str]:
    logger.info("service_info", service="privratnik")
    return {"service": "privratnik", "status": "stub"}
