from __future__ import annotations

from services.lib.app_factory import create_basic_app

app, logger = create_basic_app("malinovka")


@app.get("/info")
async def info() -> dict[str, str]:
    logger.info("service_info", service="malinovka")
    return {"service": "malinovka", "status": "stub"}
