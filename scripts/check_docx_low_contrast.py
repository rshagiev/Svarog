#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from services.leshiy import api as leshiy_api


def analyze_docx(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    entries, guard = leshiy_api._load_docx_xml_entries(raw)
    highlights, _, triggers = leshiy_api._detect_docx_low_contrast(
        raw,
        leshiy_api.DOCX_LOW_CONTRAST_POLICY,
        entries=entries,
        guard_triggered=guard,
    )
    result: dict[str, object] = {
        "path": str(path),
        "mime": leshiy_api.DOCX_MIME,
        "policy": {
            "min_contrast": leshiy_api._policy_min_contrast(leshiy_api.DOCX_LOW_CONTRAST_POLICY),
            "max_highlights": leshiy_api._policy_max_highlights(leshiy_api.DOCX_LOW_CONTRAST_POLICY),
        },
        "hits": highlights,
        "triggers": sorted(triggers),
    }
    if highlights:
        result["reason_code"] = "DOCX_LOW_CONTRAST"
    else:
        result["reason_code"] = "CLEAN"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run DOCX low-contrast detector locally.")
    parser.add_argument("path", type=Path, help="Path to DOCX file to analyze")
    parser.add_argument("--json", action="store_true", help="Print raw JSON instead of pretty text")
    args = parser.parse_args()

    result = analyze_docx(args.path)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"[{result['reason_code']}] {args.path}")
    if result["hits"]:
        for idx, hit in enumerate(result["hits"], start=1):
            snippet = hit.get("text", "")[:80]
            ratio = hit.get("contrast")
            fg = hit.get("fg")
            bg = hit.get("bg")
            triggers = ", ".join(hit.get("triggers", []))
            print(f"  #{idx}: ratio={ratio} fg={fg} bg={bg} triggers=[{triggers}] text={snippet!r}")
    else:
        print("  (нет низкоконтрастных run'ов)")


if __name__ == "__main__":
    main()
