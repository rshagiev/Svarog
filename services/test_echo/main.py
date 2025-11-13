from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Test Echo", version="0.1.0")


class EchoEnvelope(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


@app.post("/echo")
async def echo(body: EchoEnvelope) -> dict[str, Any]:
    return {"ok": True, "echoed": body.payload}


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
