#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from urllib import error, request

URL = "http://localhost:8000/health/cluster"


def main() -> None:
    try:
        with request.urlopen(URL, timeout=5) as response:
            body = response.read()
    except error.URLError as exc:
        print(f"failed to fetch {URL}: {exc}", file=sys.stderr)
        sys.exit(1)

    if not body:
        print("health/cluster returned empty response", file=sys.stderr)
        sys.exit(1)

    try:
        document = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        print(f"broken JSON from {URL}: {exc}", file=sys.stderr)
        sys.exit(1)

    print(json.dumps(document, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
