from __future__ import annotations

from pathlib import Path

from scripts import migrate_chat_uploads_layout as layout


def test_path_mapper_roundtrip(tmp_path):
    mapper = layout.PathMapper([f"/app/data={tmp_path}"])
    remote_path = Path("/app/data/chat_uploads/demo.bin")
    local = mapper.to_local(remote_path)
    assert local == tmp_path.resolve(strict=False) / "chat_uploads" / "demo.bin"
    round_trip = mapper.to_remote(local)
    assert round_trip == str(remote_path.resolve(strict=False))


def test_detect_orphans_filters_known(tmp_path):
    upload_dir = tmp_path
    known_file = upload_dir / "keep.bin"
    known_file.write_text("keep")
    orphan_file = upload_dir / "orphan.bin"
    orphan_file.write_text("orphan")

    orphans = layout._detect_orphans(upload_dir, {"keep.bin"}, older_than_days=None)
    assert [info.path.name for info in orphans] == ["orphan.bin"]


def test_build_paths_normalizes_domain(tmp_path):
    quarantine, vetted = layout._build_paths(tmp_path, "HR", "a.txt")
    assert quarantine == tmp_path / "hr" / "quarantine" / "a.txt"
    assert vetted == tmp_path / "hr" / "vetted" / "a.txt"
