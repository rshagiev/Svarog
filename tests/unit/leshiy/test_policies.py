from __future__ import annotations

import pytest

from services.leshiy import policies


def test_normalize_policy_id_adds_prefix():
    assert policies.normalize_policy_id("demo") == "preset-demo"
    assert policies.normalize_policy_id("preset-ready") == "preset-ready"


def test_normalize_policy_id_raises_on_empty():
    with pytest.raises(ValueError):
        policies.normalize_policy_id("   ")


def test_load_policy_missing_file_returns_defaults(tmp_path):
    loaded = policies.load_policy("demo-policy", policy_dir=tmp_path)
    assert loaded.policy_id == "preset-demo-policy"
    assert loaded.source == "file"
    assert loaded.body["policy_id"] == "preset-demo-policy"
    assert loaded.body["version"].startswith("file:")


def test_load_policy_invalid_json_is_zeroed(tmp_path):
    file_path = tmp_path / "pol-preset-broken.json"
    file_path.write_text("{not-json")
    loaded = policies.load_policy("broken", policy_dir=tmp_path)
    assert loaded.body["policy_id"] == "preset-broken"
    assert loaded.body.get("some") is None
