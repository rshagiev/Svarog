from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


def test_clean_display_name_none() -> None:
    assert gateway_api._clean_display_name(None) is None


def test_clean_username_requires_value() -> None:
    with pytest.raises(ValueError):
        gateway_api._clean_username("   ")

