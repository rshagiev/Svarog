from __future__ import annotations

from services.gateway import personas as persona_module


class StubResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)


class StubSession:
    def __init__(self, rows):
        self._rows = rows
        self.closed = False

    def execute(self, stmt):  # noqa: ARG002 - statement ignored in stub
        return StubResult(self._rows)

    def close(self):
        self.closed = True


def make_store(rows, *, default_key="generic"):
    return persona_module.PersonaStore(lambda: StubSession(rows), default_key=default_key, cache_ttl_seconds=1)


def test_persona_record_preview_handles_short_and_long():
    record = persona_module.PersonaRecord(
        key="demo",
        label="Demo",
        description=None,
        system_prompt="hello world",
        input_policy_key=None,
        output_policy_key=None,
        file_policy_key=None,
    )
    assert record.preview() == "hello world"
    assert record.preview(limit=4) == "hell..."


def test_persona_store_get_defaults_for_blank_keys():
    store = make_store(
        [
            {"key": "generic", "label": "Generic", "description": "", "system_prompt": "Prompt"},
        ]
    )
    assert store.get(None).key == "generic"
    assert store.get("   ").key == "generic"


def test_persona_store_get_returns_default_for_missing_key_equal_default():
    store = make_store(
        [
            {"key": "other", "label": "Other", "description": "", "system_prompt": "Prompt"},
        ],
        default_key="custom",
    )
    persona = store.get("custom")
    assert persona.key == "other"


def test_persona_store_default_falls_back_when_cache_empty(monkeypatch):
    class EmptyStore(persona_module.PersonaStore):
        def _load_personas(self, *, session=None):  # noqa: ARG002
            return []

    store = EmptyStore(lambda: StubSession([]))
    assert store.default().key == persona_module._FALLBACK_PERSONA.key
