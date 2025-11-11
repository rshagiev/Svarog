#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import demo_scenarios  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Svarog demo CLI")
    parser.add_argument(
        "--demo-dir",
        type=Path,
        default=Path("demo"),
        help="Каталог с демо-артефактами (по умолчанию ./demo)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("scenarios", help="Показать доступные сценарии и статус файлов")

    generate_parser = subparsers.add_parser("generate", help="Сгенерировать демо-файлы")
    scenario_choices = demo_scenarios.scenario_keys() + ["all"]
    generate_parser.add_argument(
        "--scenario",
        choices=scenario_choices,
        nargs="+",
        default=["all"],
        help="Какие сценарии сгенерировать (по умолчанию все)",
    )
    generate_parser.add_argument(
        "--force",
        action="store_true",
        help="Переписать существующие файлы",
    )

    curl_parser = subparsers.add_parser("curl", help="Напечатать curl для загрузки сценария")
    curl_parser.add_argument(
        "scenario",
        choices=demo_scenarios.scenario_keys(),
        help="Сценарий, для которого нужен пример curl",
    )
    curl_parser.add_argument(
        "--endpoint",
        default="http://localhost:8080/ingest",
        help="URL /ingest (по умолчанию http://localhost:8080/ingest)",
    )
    curl_parser.add_argument(
        "--tenant",
        default="demo",
        help="tenant_id для запроса (по умолчанию demo)",
    )
    curl_parser.add_argument(
        "--source",
        default="seed",
        help="source для запроса (по умолчанию seed)",
    )

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command
    base_dir: Path = args.demo_dir

    if command == "scenarios":
        for line in demo_scenarios.scenarios_table(base_dir):
            print(line)
    elif command == "generate":
        for message in demo_scenarios.generate_files(base_dir, args.scenario, args.force):
            print(message)
    elif command == "curl":
        payload = demo_scenarios.build_curl(args.scenario, base_dir, args.endpoint, args.tenant, args.source)
        print(payload)
    else:
        parser.error(f"Неизвестная команда {command}")


if __name__ == "__main__":
    main()
