from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from services.leshiy import policies
from tests.conftest import InMemoryDB


def test_load_policy_prefers_db() -> None:
    store = InMemoryDB()
    body = {"docx_low_contrast": {"enabled": False}}
    store.policy_versions.append(
        {
            "policy_id": "preset-balanced",
            "version": "db-v1",
            "body": body,
            "signer": "demo",
            "signature": "sig",
            "created_at": datetime.now(timezone.utc),
        }
    )
    session = store.session_factory()

    loaded = policies.load_policy("preset-balanced", session)

    assert loaded.source == "db"
    assert loaded.policy_id == "preset-balanced"
    assert loaded.version == "db-v1"
    assert loaded.body == body


def test_load_policy_falls_back_to_file(tmp_path: Path) -> None:
    policy_dir = tmp_path
    path = policy_dir / "pol-preset-balanced.json"
    payload = {
        "policy_id": "preset-balanced",
        "version": "2025-01-01",
        "docx_low_contrast": {"enabled": True},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")

    loaded = policies.load_policy("balanced", None, policy_dir=policy_dir)

    assert loaded.source == "file"
    assert loaded.policy_id == "preset-balanced"
    assert loaded.version.startswith("file:")
    assert loaded.body["docx_low_contrast"]["enabled"] is True
