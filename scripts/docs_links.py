#!/usr/bin/env python3.11
"""Simple checker for markdown links inside docs."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
MARKDOWN = list(DOCS.rglob("*.md"))
LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

IGNORED_PREFIXES = ("http://", "https://", "mailto:", "#", "javascript:")


def is_local(link: str) -> bool:
    link = link.strip()
    return link and not link.startswith(IGNORED_PREFIXES)


def resolve_target(base: Path, target: str) -> Path | None:
    target = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not target:
        return None
    candidate = (base.parent / target).resolve()
    if candidate.exists():
        return candidate
    if candidate.suffix == "":
        md = candidate.with_suffix(".md")
        if md.exists():
            return md
        idx = candidate / "index.md"
        if idx.exists():
            return idx
    return None


def main() -> None:
    missing: dict[Path, list[str]] = {}
    for path in MARKDOWN:
        content = path.read_text(encoding="utf-8")
        for match in LINK_PATTERN.finditer(content):
            target = match.group(1)
            if not is_local(target):
                continue
            resolved = resolve_target(path, target)
            if resolved is None:
                missing.setdefault(path, []).append(target)
    if missing:
        for path, targets in missing.items():
            print(f"{path.relative_to(ROOT)}: missing {len(targets)} links")
            for link in targets:
                print(f"  - {link}")
        raise SystemExit(1)
    print("Markdown link check passed.")


if __name__ == "__main__":
    main()
