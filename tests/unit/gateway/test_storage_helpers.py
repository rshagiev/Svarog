from __future__ import annotations

from pathlib import Path

import pytest

from services.gateway import api as gateway_api


@pytest.fixture()
def uploads_dir(tmp_path, monkeypatch) -> Path:
    base = (tmp_path / "chat_uploads").resolve()
    base.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", base)
    return base


def test_chat_file_paths_rejects_escape(monkeypatch, tmp_path):
    base = (tmp_path / "safe_uploads").resolve()
    base.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", base)
    with pytest.raises(gateway_api.ChatUploadPathError):
        gateway_api._chat_file_paths("../outside", "file.txt")


def test_move_chat_file_moves_when_destination_missing(uploads_dir):
    source = uploads_dir / "generic" / "quarantine" / "file.bin"
    destination = uploads_dir / "generic" / "vetted" / "file.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"hello")

    gateway_api._move_chat_file(source, destination)

    assert destination.read_bytes() == b"hello"
    assert not source.exists()


def test_move_chat_file_noop_when_destination_exists(uploads_dir):
    source = uploads_dir / "generic" / "quarantine" / "file.bin"
    destination = uploads_dir / "generic" / "vetted" / "file.bin"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(b"existing")

    gateway_api._move_chat_file(source, destination)

    assert destination.read_bytes() == b"existing"
    assert not source.exists()


def test_move_chat_file_removes_duplicate_when_sizes_match(uploads_dir):
    source = uploads_dir / "generic" / "quarantine" / "file.bin"
    destination = uploads_dir / "generic" / "vetted" / "file.bin"
    source.parent.mkdir(parents=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = b"duplicate-data"
    source.write_bytes(payload)
    destination.write_bytes(payload)

    gateway_api._move_chat_file(source, destination)

    assert destination.read_bytes() == payload
    assert not source.exists()
