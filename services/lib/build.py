from __future__ import annotations

import os
import socket


def get_build_info() -> dict[str, str]:
    return {
        "service": os.getenv("SERVICE_NAME", "unknown"),
        "build_sha": os.getenv("SERVICE_BUILD_SHA", "dev"),
        "build_time": os.getenv("SERVICE_BUILD_TIME", "unknown"),
        "hostname": socket.gethostname(),
    }
