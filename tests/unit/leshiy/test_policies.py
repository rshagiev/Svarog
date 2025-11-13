from __future__ import annotations

import pytest

from services.leshiy import policies


def test_normalize_policy_key_handles_aliases():
    assert policies.normalize_policy_key("Docx_Default") == "docx_default"
    assert policies.normalize_policy_key("preset-balanced") == "docx_default"


def test_normalize_policy_key_raises_on_empty():
    with pytest.raises(ValueError):
        policies.normalize_policy_key("   ")


def test_load_policy_missing_file_returns_defaults(tmp_path):
    loaded = policies.load_policy("demo-policy", policy_dir=tmp_path)
    assert loaded.policy_key == "demo-policy"
    assert loaded.source == "file"
    assert loaded.version is None
    assert loaded.version_id is None
    assert loaded.body["policy_key"] == "demo-policy"


def test_load_policy_invalid_json_is_zeroed(tmp_path):
    file_path = tmp_path / "pol-preset-broken.json"
    file_path.write_text("{not-json")
    loaded = policies.load_policy("broken", policy_dir=tmp_path)
    assert loaded.body["policy_key"] == "broken"
    assert loaded.body.get("some") is None
