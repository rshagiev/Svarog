from __future__ import annotations

from services.lib.app_factory import create_basic_app

app, logger = create_basic_app("sokol")


@app.get("/info")
async def info() -> dict[str, str]:
    logger.info("service_info", service="sokol")
    return {"service": "sokol", "status": "stub"}
