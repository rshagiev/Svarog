from __future__ import annotations

from services.lib.app_factory import create_basic_app

app, logger = create_basic_app("mara")


@app.get("/info")
async def info() -> dict[str, str]:
    logger.info("service_info", service="mara")
    return {"service": "mara", "status": "stub"}
