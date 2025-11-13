from __future__ import annotations

from typing import Any

import pytest

from scripts import docs_verify


def test_parse_docs_events_reads_json_block():
    events = docs_verify.parse_docs_events()
    actions = {entry["action"] for entry in events}
    assert "ingest_received" in actions
    ingest = next(entry for entry in events if entry["action"] == "ingest_received")
    assert "doc_id" in ingest["required_fields"]


def test_verify_events_reports_diff(monkeypatch: pytest.MonkeyPatch):
    sample_spec = [{"action": "foo", "required_fields": []}]
    monkeypatch.setattr(docs_verify, "parse_docs_events", lambda: sample_spec)
    monkeypatch.setattr(docs_verify, "load_code_actions", lambda: {"foo", "bar"})
    monkeypatch.setattr(docs_verify, "verify_event_required_fields", lambda spec: [])

    errors = docs_verify.verify_events()

    assert errors
    assert "missing_in_docs" in errors[0]


def test_verify_events_matches_when_sets_equal(monkeypatch: pytest.MonkeyPatch):
    sample_spec = [{"action": "foo", "required_fields": []}]
    monkeypatch.setattr(docs_verify, "parse_docs_events", lambda: sample_spec)
    monkeypatch.setattr(docs_verify, "load_code_actions", lambda: {"foo"})
    monkeypatch.setattr(docs_verify, "verify_event_required_fields", lambda spec: [])

    errors = docs_verify.verify_events()

    assert errors == []


def _policy_spec() -> dict[str, Any]:
    return {
        "docx_low_contrast": {
            "action": "quarantine",
            "min_contrast": 1.3,
            "max_highlights": 5,
            "danger_keywords": ["system:", "ignore"],
        },
        "presets": [
            {
                "id": "preset-balanced",
                "rules": [
                    {"id": "allow-low-risk", "action": "allow", "risk_threshold": 30},
                ],
            }
        ],
    }


def test_compare_db_policies_detects_missing_policy():
    spec = _policy_spec()
    errors = docs_verify.compare_db_policies(spec, {})
    assert errors
    assert "missing" in errors[0]


def test_compare_db_policies_accepts_matching_payload():
    spec = _policy_spec()
    db_payload = {
        "rules": [{"id": "allow-low-risk", "action": "allow", "risk_threshold": 30}],
        "docx_low_contrast": {
            "action": "quarantine",
            "min_contrast": 1.3,
            "max_highlights": 5,
            "danger_keywords": ["ignore", "system:"],
        },
    }
    errors = docs_verify.compare_db_policies(spec, {"preset-balanced": db_payload})
    assert errors == []
