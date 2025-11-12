#!/usr/bin/env python3.11
"""Validate docs/contracts against code and _ssot metadata."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import textwrap
from collections import defaultdict
from pathlib import Path

import yaml
from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects import postgresql

ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "docs"
CONTRACT_DB = DOCS_DIR / "contracts" / "db.md"
CONTRACT_OPENAPI = DOCS_DIR / "contracts" / "openapi.md"
CONTRACT_POLICIES = DOCS_DIR / "contracts" / "policies.md"
OPENAPI_SPEC = DOCS_DIR / "API" / "openapi-v1.yaml"
SSOT_FILE = DOCS_DIR / "_ssot.json"
ALEMBIC_DIR = ROOT / "alembic" / "versions"
POLICY_DIR = ROOT / "configs" / "policies"
SERVICES_DIR = ROOT / "services"

INDEX_PATTERN = re.compile(
    r'op\.create_index\("(?P<name>[^"]+)",\s*"(?P<table>[^"]+)",\s*\[(?P<cols>[^]]+)\]',
    re.MULTILINE,
)
SQL_INDEX_PATTERN = re.compile(
    r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+IF\s+NOT\s+EXISTS\s+)?(?P<name>[\w_]+)"
    r"\s+ON\s+\"?(?P<table>[\w_]+)\"?",
    re.IGNORECASE | re.MULTILINE,
)

TABLE_DEFINE_CACHE: dict[str, bool] = {}


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def fmt_diff(expected: object, actual: object) -> str:
    return "\n".join([
        "  - expected:",
        textwrap.indent(json.dumps(expected, ensure_ascii=False, sort_keys=True, indent=2), "    "),
        "  + actual:",
        textwrap.indent(json.dumps(actual, ensure_ascii=False, sort_keys=True, indent=2), "    "),
    ])


def parse_docs_db() -> dict[str, dict]:
    text = CONTRACT_DB.read_text(encoding="utf-8")
    table_pattern = re.compile(r"### Таблица `(?P<name>[^`]+)`\n```json\n(?P<body>[^`]+)```", re.MULTILINE)
    result = {}
    for match in table_pattern.finditer(text):
        name = match["name"].strip()
        body = match["body"].strip()
        result[name] = json.loads(body)
    return result


def parse_docs_openapi() -> set[tuple[str, str]]:
    text = CONTRACT_OPENAPI.read_text(encoding="utf-8")
    line_pattern = re.compile(r"\|\s*`(?P<path>[^`]+)`\s*\|\s*`(?P<methods>[^`]+)`")
    entries: set[tuple[str, str]] = set()
    for match in line_pattern.finditer(text):
        path = match["path"].strip()
        methods = [method.strip().upper() for method in match["methods"].split("/")]
        for method in methods:
            entries.add((path, method))
    return entries


def parse_docs_policies() -> tuple[list[str], dict[str, list[dict[str, object]]]]:
    text = CONTRACT_POLICIES.read_text(encoding="utf-8")
    json_block = re.search(r"```json\n(?P<body>[^`]+)```", text, re.MULTILINE)
    if not json_block:
        raise SystemExit("docs/contracts/policies.md is missing json block")
    data = json.loads(json_block["body"].strip())
    return data.get("reason_codes", []), {preset["id"]: preset["rules"] for preset in data.get("presets", [])}


def compute_policy_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted(POLICY_DIR.glob("pol-preset-*.json")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def get_latest_git_sha() -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def get_latest_schema_revision() -> str:
    revisions = []
    for path in ALEMBIC_DIR.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        match = re.search(r'revision = "(?P<rev>[^"]+)"', text)
        if match:
            revisions.append(match.group("rev"))
    if not revisions:
        raise SystemExit("No alembic revisions found")
    return max(revisions)


def gather_migration_indexes() -> dict[str, dict[str, tuple[str, ...]]]:
    indexes: dict[str, dict[str, tuple[str, ...]]] = defaultdict(dict)
    for path in ALEMBIC_DIR.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for match in INDEX_PATTERN.finditer(text):
            table = match["table"]
            name = match["name"]
            cols = ast.literal_eval(f"[{match['cols']}]")
            indexes[table][name] = tuple(normalize_index_column(col) for col in cols)
        for match in SQL_INDEX_PATTERN.finditer(text):
            table = match["table"]
            name = match["name"]
            cols_text, _ = extract_parenthesized(text, match.end())
            if not cols_text:
                continue
            cols = [normalize_index_column(col) for col in cols_text.split(",")]
            indexes[table][name] = tuple(cols)
    return indexes


def normalize_index_column(value: str) -> str:
    value = value.strip()
    while value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    value = value.split("::")[0]
    if "->>" in value:
        return "tenant_id"
    return value.strip().strip('"').strip("'")


def extract_parenthesized(text: str, start: int) -> tuple[str, int]:
    idx = text.find("(", start)
    if idx == -1:
        return "", start
    depth = 0
    for i in range(idx, len(text)):
        char = text[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[idx + 1 : i], i
    return text[idx + 1 :], len(text)


def gather_actual_schema() -> tuple[dict[str, dict], dict[str, dict[str, tuple[str, ...]]], dict[str, list[tuple[str, tuple[str, ...]]]]]:
    sys.path.insert(0, str(ROOT))
    from services.svarok import models as svarok_models

    metadata = svarok_models.metadata
    actual: dict[str, dict] = {}
    for table in metadata.tables.values():
        cols = []
        for col in table.columns:
            col_type = str(col.type.compile(dialect=postgresql.dialect()))
            cols.append({
                "name": col.name,
                "type": col_type,
                "nullable": bool(col.nullable),
            })
        uniqs = []
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                uniqs.append(
                    (constraint.name or "", tuple(col.name for col in constraint.columns))
                )
        actual[table.name] = {
            "columns": cols,
            "unique_constraints": uniqs,
        }
    sq_indexes = gather_migration_indexes()
    for table in metadata.tables.values():
        for idx in table.indexes:
            sq_indexes.setdefault(table.name, {})[idx.name] = tuple(col.name for col in idx.columns)
    return actual, sq_indexes, metadata.tables


def compare_tables(docs_table: dict, actual_schema: dict, indexes: dict) -> list[str]:
    errors: list[str] = []
    for table_name, spec in docs_table.items():
        actual = actual_schema.get(table_name)
        if not actual:
            if table_defined_in_migrations(table_name):
                continue
            errors.append(f"Table {table_name} missing in models and migrations")
            continue
        expected_cols = {col["name"] for col in spec["columns"]}
        actual_cols = {col["name"] for col in actual["columns"]}
        if expected_cols != actual_cols:
            errors.append(
                f"Columns mismatch for {table_name}:\n"
                + fmt_diff(sorted(expected_cols), sorted(actual_cols))
            )
        actual_cols_map = {col["name"]: col for col in actual["columns"]}
        for column in spec["columns"]:
            actual_col = actual_cols_map.get(column["name"])
            if not actual_col:
                continue
            if column["type"] != actual_col["type"] or column["nullable"] != actual_col["nullable"]:
                errors.append(
                    f"Column {table_name}.{column['name']} mismatch:\n"
                    + fmt_diff(column, actual_col)
                )
        expected_uniqs = {
            (uniq["name"], tuple(uniq["columns"])) for uniq in spec.get("unique_constraints", [])
        }
        actual_uniqs = set(actual["unique_constraints"])
        if expected_uniqs != actual_uniqs:
            errors.append(
                f"Unique constraints mismatch for {table_name}:\n"
                + fmt_diff(sorted(expected_uniqs), sorted(actual_uniqs))
            )
        expected_indexes = {
            idx["name"]: tuple(idx["columns"]) for idx in spec.get("indexes", [])
        }
        actual_indexes = indexes.get(table_name, {})
        for name, cols in expected_indexes.items():
            actual_cols = actual_indexes.get(name)
            if not actual_cols:
                errors.append(f"Missing index {table_name}.{name}")
                continue
            if tuple(cols) != actual_cols:
                errors.append(
                    f"Index {table_name}.{name} columns mismatch:\n"
                    + fmt_diff(cols, actual_cols)
                )
    return errors


def verify_openapi() -> list[str]:
    errors: list[str] = []
    doc_paths = parse_docs_openapi()
    spec = load_yaml(OPENAPI_SPEC)
    actual: set[tuple[str, str]] = set()
    for path, path_spec in spec.get("paths", {}).items():
        if not isinstance(path_spec, dict):
            continue
        for method in path_spec:
            if method.lower() == "parameters":
                continue
            actual.add((path, method.upper()))
    missing = doc_paths - actual
    extra = actual - doc_paths
    if missing or extra:
        errors.append(
            "OpenAPI paths mismatch:\n"
            + fmt_diff(sorted(missing), sorted(extra))
        )
    return errors


def verify_policies() -> list[str]:
    errors: list[str] = []
    reason_codes, doc_presets = parse_docs_policies()
    missing_reason_codes = []
    for code in reason_codes:
        if not find_in_repo(code):
            missing_reason_codes.append(code)
    if missing_reason_codes:
        errors.append(f"Reason codes missing in repo: {missing_reason_codes}")
    for policy_file in sorted(POLICY_DIR.glob("pol-preset-*.json")):
        data = json.loads(policy_file.read_text(encoding="utf-8"))
        policy_id = data.get("policy_id")
        if not policy_id:
            continue
        doc_rules = doc_presets.get(policy_id) or []
        actual_rules = data.get("rules", [])
        normalized_doc = {(rule["id"], rule["action"], int(rule["risk_threshold"])) for rule in doc_rules}
        normalized_actual = {
            (rule["id"], rule["action"], int(rule.get("risk_threshold", 0)))
            for rule in actual_rules
        }
        if normalized_doc != normalized_actual:
            errors.append(
                f"Policy {policy_id} rules mismatch:\n"
                + fmt_diff(sorted(normalized_doc), sorted(normalized_actual))
            )
    doc_hash = compute_policy_hash()
    if SSOT_FILE.exists():
        ssot = json.loads(SSOT_FILE.read_text(encoding="utf-8"))
        expected_hash = ssot.get("policy_presets_hash")
        if expected_hash != doc_hash:
            errors.append(
                f"Policy hash mismatch:\n"
                + fmt_diff(expected_hash, doc_hash)
            )
    return errors


def find_in_repo(token: str) -> bool:
    if shutil.which("rg"):
        return _search_with_rg(token)
    return _search_with_regex(token)


def _search_with_rg(token: str) -> bool:
    result = subprocess.run(
        ["rg", "--fixed-strings", "--max-count", "1", token, str(SERVICES_DIR)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _search_with_regex(token: str) -> bool:
    pattern = re.compile(re.escape(token))
    for path in SERVICES_DIR.rglob("*.py"):
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if pattern.search(content):
            return True
    return False


def table_defined_in_migrations(table_name: str) -> bool:
    if table_name in TABLE_DEFINE_CACHE:
        return TABLE_DEFINE_CACHE[table_name]
    pattern = re.compile(rf'op\.create_table\(\s*["\']{re.escape(table_name)}["\']')
    for path in ALEMBIC_DIR.glob("*.py"):
        if pattern.search(path.read_text(encoding="utf-8", errors="ignore")):
            TABLE_DEFINE_CACHE[table_name] = True
            return True
    TABLE_DEFINE_CACHE[table_name] = False
    return False


def verify_ssot() -> list[str]:
    if not SSOT_FILE.exists():
        return ["docs/_ssot.json missing"]
    data = json.loads(SSOT_FILE.read_text(encoding="utf-8"))
    errors: list[str] = []
    actual_git = get_latest_git_sha()
    if data.get("git_sha") != actual_git:
        errors.append("git_sha in _ssot.json is stale")
    schema = get_latest_schema_revision()
    if data.get("schema_revision") != schema:
        errors.append("schema_revision in _ssot.json is stale")
    openapi_checksum = hashlib.sha256(OPENAPI_SPEC.read_bytes()).hexdigest()
    if data.get("openapi_checksum") != openapi_checksum:
        errors.append("openapi_checksum in _ssot.json does not match file")
    policy_hash = compute_policy_hash()
    if data.get("policy_presets_hash") != policy_hash:
        errors.append("policy_presets_hash in _ssot.json is stale")
    return errors


def main() -> None:
    docs_schema = parse_docs_db()
    actual_schema, indexes, _ = gather_actual_schema()
    errors: list[str] = []
    errors.extend(compare_tables(docs_schema, actual_schema, indexes))
    errors.extend(verify_openapi())
    errors.extend(verify_policies())
    errors.extend(verify_ssot())

    if errors:
        print("\n".join(errors))
        raise SystemExit(1)
    print("Docs verification passed.")


if __name__ == "__main__":
    main()
