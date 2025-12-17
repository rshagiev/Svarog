# StorageFlowReport

## As-is baseline (before Option B)
- `/chat/upload` used to place every file flatly under `CHAT_UPLOAD_DIR/<file_id>_<name>` and persist that absolute path verbatim into `chat_files.stored_path`.
- `tool_chat_file_load` / `tool_chat_files_load` always read from `stored_path`; worker never touched the filesystem (no shared volume in `infra/compose/docker-compose.yml`).
- Vetting only flipped `vet_status`/`vet_reason` in Postgres; files stayed where they landed, causing a flat “svalka” directory.

## Current layout (Option B implemented)
- Uploads now go to domain-scoped quarantine: `CHAT_UPLOAD_DIR/<domain_key>/quarantine/<file_id>_<safe_name>` (services/gateway/api.py:6055-6156). Filenames are sanitized (`_sanitize_upload_filename`) and parents are created lazily.
- When `tool_chat_file_vet` finishes with `vet_status == vetted_ok`, gateway moves the blob to `.../<domain_key>/vetted/<basename>` via `_move_chat_file` (atomic rename with copy/unlink fallback) and updates `chat_files.stored_path` in the same transaction (services/gateway/api.py:6904-6987).
- Blocked/error files remain in quarantine. Structured logs `chat_file_storage_moved` / `chat_file_storage_move_failed` include `file_id`, `domain_key`, old/new paths, `vet_trace_id`.
- Internal tool loaders now return `stored_path` for observability (`/internal/tools/chat-file/load`, `/internal/tools/chat-files/load`).

## Key code pointers
- Path helpers: `_sanitize_upload_filename`, `_chat_file_paths`, `_move_chat_file` (services/gateway/api.py:210-260, 227+).
- Upload write + DB insert: services/gateway/api.py:6055-6170.
- Vet completion + move + stored_path update: services/gateway/api.py:6904-6990.
- Byte readers: `tool_chat_file_load` and `tool_chat_files_load` still read `stored_path` directly (services/gateway/api.py:6769-6811, 7244-7286).
- Worker volume reality: only gateway has `../../data` bind-mounted (`infra/compose/docker-compose.yml:20-59`); worker has none, so all FS work remains in gateway/tools.

## Migration capability
- `scripts/migrate_chat_uploads_layout.py` performs a dry-run by default, reading `chat_files` + `data_domains` and computing targets: vetted→`.../vetted/`, others→`.../quarantine/`. In `--apply` it moves files (os.replace with fallback), updates `stored_path`, and resolves collisions by suffixing `_dupN`.
- `--path-map SRC=DST` (repeatable) lets host tooling resolve container paths, e.g. `--path-map /app/data=./data` maps DB-stored `/app/data/...` into the local checkout. Stored paths are written back using the inverse map so containers still see `/app/data/...`.
- Statistics printed: total, missing, exists, already_in_place, would_move, moved, collisions, skipped_equal, renamed, orphan_candidates, orphans_quarantined, db_tracked_in_root. The report also lists every `db_tracked_in_root` row (file_id, old path, expected target, exists).
- Safe to re-run; only missing files are skipped with a warning.

## Root cleanup / orphans
- `--report-orphans` (default true in dry-run) scans `CHAT_UPLOAD_DIR` root, collects basenames referenced in DB, and lists any files in the root whose basename is unknown. Optional `--older-than-days N` ignores recent uploads when scrubbing prod.
- `--quarantine-orphans` (requires `--apply`) moves the unknown files into `CHAT_UPLOAD_DIR/_orphaned/<timestamp>/` and writes `orphan_manifest.json` (name, size, mtime, original path, new path). Nothing is deleted.
- Suggested host command:  
  `DATABASE_URL=postgresql+psycopg://svarok:svarok@127.0.0.1:5432/svarok \\`  
  &nbsp;&nbsp;`python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data --report-orphans` (dry-run)  
  `DATABASE_URL=... python3 scripts/migrate_chat_uploads_layout.py --apply --upload-dir ./data/chat_uploads --path-map /app/data=./data --quarantine-orphans` (apply + quarantine).

## Runbook (safe rollout)
1) Freeze uploads/vet jobs (or schedule downtime).  
2) Backup `data/chat_uploads` (host directory mounted into gateway).  
3) Dry-run with path mapping + reports: `python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data` → inspect `missing/collisions/db_tracked_in_root/orphan_report`.  
4) Apply + orphan quarantine: `python3 scripts/migrate_chat_uploads_layout.py --apply --upload-dir ./data/chat_uploads --path-map /app/data=./data --quarantine-orphans`.  
5) Run smokes: `bash scripts/vet_worker_smoke.sh` (expects `/vetted/` in stored_path) and `SVAROK_DATA_DOMAIN_KEYS=accounting,security bash scripts/demo_data_access_smoke.sh`.  
6) Manual check: upload a file, confirm it first lands in `<domain>/quarantine/` then, after `vetted_ok`, moves to `<domain>/vetted/`.  
7) Keep script for reruns; legacy flat paths stay readable because readers rely on `stored_path`.
