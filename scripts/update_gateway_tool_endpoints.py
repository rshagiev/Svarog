#!/usr/bin/env python3

from __future__ import annotations

import argparse
import os
import sys
from typing import Mapping

import sqlalchemy as sa


DEFAULT_CONTAINER_BASE = "http://gateway"
DEFAULT_HOSTNAME = "host.docker.internal"
DEFAULT_PORT = "8000"

TOOL_ENDPOINTS: Mapping[str, str] = {
    "chat_file_loader": "/internal/tools/chat-file/load",
    "chat_file_vet_guard": "/internal/tools/chat-file/vet",
    "chat_files_guard": "/internal/tools/chat-files/guard",
    "chat_files_loader": "/internal/tools/chat-files/load",
    "chat_file_analysis": "/internal/tools/chat-files/analyze",
    "chat_input_guard": "/internal/tools/chat-guard/input",
    "chat_llm": "/internal/tools/chat-guard/llm",
    "chat_output_guard": "/internal/tools/chat-guard/output",
}


def _database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set; cannot rewrite tool endpoints.", file=sys.stderr)
        sys.exit(1)
    return url


def _normalize_base(base_url: str) -> str:
    cleaned = base_url.strip()
    if cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    return cleaned


def _resolve_base(args: argparse.Namespace) -> str:
    if args.base_url:
        return _normalize_base(args.base_url)
    if args.mode == "hot":
        hostname = args.host or os.getenv("HOT_GATEWAY_HOST") or DEFAULT_HOSTNAME
        port = args.port or os.getenv("GATEWAY_PORT") or DEFAULT_PORT
        return _normalize_base(f"http://{hostname}:{port}")
    return _normalize_base(DEFAULT_CONTAINER_BASE)


def _rewrite_tools(engine: sa.Engine, base_url: str) -> int:
    total = 0
    with engine.begin() as conn:
        for tool_name, suffix in TOOL_ENDPOINTS.items():
            target = f"{base_url}{suffix}"
            result = conn.execute(
                sa.text("UPDATE tools SET endpoint_url = :url WHERE name = :name"),
                {"url": target, "name": tool_name},
            )
            total += result.rowcount or 0
    return total


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rewrite internal tool endpoint URLs for gateway hot/cold modes."
    )
    parser.add_argument(
        "--mode",
        choices=("hot", "cold"),
        default="hot",
        help="hot -> point at host gateway, cold -> point back at compose gateway",
    )
    parser.add_argument(
        "--base-url",
        help="Override base URL (e.g. http://host.docker.internal:8000). "
        "If omitted will derive from --mode/--host/--port.",
    )
    parser.add_argument(
        "--host",
        help="Host name for hot mode (default: host.docker.internal or $HOT_GATEWAY_HOST).",
    )
    parser.add_argument(
        "--port",
        help="Port for hot mode (default: GATEWAY_PORT env or 8000).",
    )
    args = parser.parse_args()

    base_url = _resolve_base(args)
    engine = sa.create_engine(_database_url())
    updated = _rewrite_tools(engine, base_url)
    print(f"Rewrote {updated} tool endpoints to {base_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
