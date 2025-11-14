from __future__ import annotations

import pytest
from pydantic import ValidationError

from services.gateway import api as gateway_api


def test_persona_create_requires_core_fields():
    with pytest.raises(ValidationError):
        gateway_api.PersonaCreateRequest(key="  ", label="Valid", system_prompt="Prompt")
    with pytest.raises(ValidationError):
        gateway_api.PersonaCreateRequest(key="generic", label=" ", system_prompt="Prompt")
    with pytest.raises(ValidationError):
        gateway_api.PersonaCreateRequest(key="generic", label="Valid", system_prompt=" ")


def test_persona_create_trims_optional_policy_keys():
    payload = gateway_api.PersonaCreateRequest(
        key="  SPECIAL  ",
        label="  Helper ",
        system_prompt="  Do stuff ",
        input_policy_key="  input ",
        output_policy_key=" ",
        file_policy_key=None,
    )
    assert payload.key == "special"
    assert payload.label == "Helper"
    assert payload.system_prompt == "Do stuff"
    assert payload.input_policy_key == "input"
    assert payload.output_policy_key is None
    assert payload.file_policy_key is None


def test_persona_update_requires_at_least_one_field():
    with pytest.raises(ValidationError):
        gateway_api.PersonaUpdateRequest()

    payload = gateway_api.PersonaUpdateRequest(label="  Label   ", input_policy_key="  input ")
    assert payload.label == "Label"
    assert payload.input_policy_key == "input"
