from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
import uuid

import pytest

from services.leshiy import policies
from tests.conftest import InMemoryDB


def test_load_policy_prefers_db() -> None:
    store = InMemoryDB()
    policy_uuid = uuid.uuid4()
    body = {"docx_low_contrast": {"enabled": False}}
    store.policies[str(policy_uuid)] = {
        "id": policy_uuid,
        "key": "docx_default",
        "description": "Docx policy",
        "created_at": datetime.now(timezone.utc),
    }
    version_uuid = uuid.uuid4()
    store.policy_versions.append(
        {
            "id": version_uuid,
            "policy_id": policy_uuid,
            "version": 2,
            "is_active": True,
            "body": body,
            "created_at": datetime.now(timezone.utc),
            "created_by": "test",
        }
    )
    session = store.session_factory()

    policies.invalidate_policy_cache("docx_default")
    loaded = policies.load_policy("docx_default", session, use_cache=False)

    assert loaded.source == "db"
    assert loaded.policy_key == "docx_default"
    assert loaded.version == 2
    assert loaded.version_id == str(version_uuid)
    assert loaded.body["docx_low_contrast"] == body["docx_low_contrast"]


def test_load_policy_falls_back_to_file(tmp_path: Path) -> None:
    policy_dir = tmp_path
    path = policy_dir / "pol-preset-docx_default.json"
    payload = {
        "policy_key": "docx_default",
        "version": 3,
        "docx_low_contrast": {"enabled": True},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")

    policies.invalidate_policy_cache("docx_default")
    loaded = policies.load_policy("docx_default", None, policy_dir=policy_dir, use_cache=False)

    assert loaded.source == "file"
    assert loaded.policy_key == "docx_default"
    assert loaded.version == 3
    assert loaded.body["docx_low_contrast"]["enabled"] is True
