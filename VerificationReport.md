# VerificationReport — Option B rollout (2025-12-17)

## What was executed
- `make dev-up` (compose rebuilt gateway/toolgate/worker/postgres with current sources).
- `DATABASE_URL=postgresql+psycopg://svarok:svarok@localhost:5432/svarok python3.11 -m alembic upgrade head`.
- Smokes:
  - `bash scripts/vet_worker_smoke.sh`
  - `SVAROK_DATA_DOMAIN_KEYS=accounting,security bash scripts/demo_data_access_smoke.sh`
- Migration commands:
  - `DATABASE_URL=postgresql+psycopg://svarok:svarok@127.0.0.1:5432/svarok python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data` (dry-run with reports).
  - `DATABASE_URL=... python3 scripts/migrate_chat_uploads_layout.py --apply --upload-dir ./data/chat_uploads --path-map /app/data=./data --quarantine-orphans --report-orphans`.
  - `DATABASE_URL=... python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data` (post-apply verification).
- Manual HR upload check: custom bash snippet (actor/user/login/upload) recorded paths in `hr/quarantine` → `hr/vetted`.

## Evidence (ids, traces, paths)
### Root junk diagnosis
- **Before cleanup (2025-12-17 00:10 UTC)**  
  - `find ./data/chat_uploads -maxdepth 1 -type f | wc -l` → **177** files directly in root.  
  - Root directories via `find ./data/chat_uploads -maxdepth 1 -type d -print`: `./data/chat_uploads`, `./data/chat_uploads/accounting`, `./data/chat_uploads/security`, `./data/chat_uploads/hr`, `./data/chat_uploads/generic`.  
  - `select count(*) from chat_files` → **25** rows total; rows whose `stored_path` lacked `/generic|accounting|hr|security/` → **24**.  
  - ⇒ ≥153 files in root had no DB reference (orphans).
- **After migration + orphan quarantine (2025-12-17 00:20 UTC)**  
  - `find ./data/chat_uploads -maxdepth 1 -type f | wc -l` → **0** stray files.  
  - Directories present: `generic/`, `accounting/`, `hr/`, `security/`, `_orphaned/20251217_001340/`.  
  - `select count(*) from chat_files where stored_path missing domain` → **0**. All 25 rows now reference `/app/data/chat_uploads/<domain>/quarantine|vetted/...`.
  - 153 orphans moved to `data/chat_uploads/_orphaned/20251217_001340/` with `orphan_manifest.json` (name, size, mtime, old/new path) for traceability.

- **Migration + orphan cleanup runs**
  - Dry-run: `python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data`  
    `would_move=24`, `db_tracked_in_root=24`, `orphan_candidates=153`.
  - Apply: `python3 scripts/migrate_chat_uploads_layout.py --apply --upload-dir ./data/chat_uploads --path-map /app/data=./data --quarantine-orphans --report-orphans`  
    `moved=24`, `orphans_quarantined=153`, `db_tracked_in_root=24` (all resolved).  
  - Post-check: same command without `--apply` returns `already_in_place=25`, `db_tracked_in_root=0`, `orphan_candidates=0`.

- **Manual upload path check**
  - Created temp user (`manual-root-check`), uploaded `manual-check.txt` to `hr`.  
  - Immediately observed file at `./data/chat_uploads/hr/quarantine/a4f1b3c3-497d-4e8b-a27d-7ca0c1aaba88_manual-check.txt`.  
  - After vet completion (`vet_status=vetted_ok`), file moved to `./data/chat_uploads/hr/vetted/a4f1b3c3-497d-4e8b-a27d-7ca0c1aaba88_manual-check.txt`.

- **Vet smoke** (`scripts/vet_worker_smoke.sh`)
  - Latest run (2025-12-17 00:15 UTC): `file_id=37f649e8-662b-494c-b6d6-e5d729812c21`, `vet_trace_id=58dbfecd-d25d-4f81-9452-70e48505a327`, `chat_trace_id=2a72c6b7-72b2-42bd-9c01-92c44f086f10`.
  - tool `chat-file/load` returned `stored_path=/app/data/chat_uploads/generic/vetted/37f649e8-662b-494c-b6d6-e5d729812c21_vet-smoke.txt`.
  - Status reached `vetted_ok`; message send succeeded.

- **Domain access smoke** (`scripts/demo_data_access_smoke.sh`)
  - accounting cycle (2025-12-17 00:18 UTC):
    - `file_id=99305c0f-755d-4f1a-ab21-41cba2404954`
    - deny trace `08de4a9b-e1ce-4503-bf08-62190a9f5016`
    - allow trace `83b0707e-2b30-4c35-a5fe-7e8492b607fc`
    - revoke trace `329e049b-0aea-49d1-a4c6-ea6cfce5cdb8`
    - vet status reached `vetted_ok` before allow step.
  - security cycle:
    - `file_id=36ddbd87-5ff5-4090-95d3-09f2c56e964c`
    - deny trace `95c11ef0-dd1f-41ce-8f21-e8ec518bc2dd`
    - allow trace `60f6160f-1060-40d1-88f9-8624e1c3a1e0`
    - revoke trace `c9f47ea1-4b34-4947-ae3a-ff0bbdcf07d1`
    - vet status reached `vetted_ok`.


## Assertions confirmed
- DB-tracked files no longer reside in `data/chat_uploads` root; `db_tracked_in_root=0` after re-run and all 25 rows now point at `/app/data/chat_uploads/<domain>/...`.
- Root directory contains only domain folders plus `_orphaned/<timestamp>`; 153 orphan artifacts quarantined with a manifest (no deletions).
- New uploads land in `<domain>/quarantine/` and, after `vetted_ok`, are moved to `<domain>/vetted/` with `stored_path` updated (see vet smoke + manual HR check).
- Worker pipeline unaffected by storage change; vet/job smokes pass end-to-end.
- Domain access flows (accounting + security) still succeed; vetting completes and ACL transitions behave as before.

## Next steps for ops
1. Backup `data/chat_uploads`, freeze uploads/vet jobs.
2. Run dry-run with mapping + report: `python3 scripts/migrate_chat_uploads_layout.py --upload-dir ./data/chat_uploads --path-map /app/data=./data`.
3. Apply with orphan quarantine: `python3 scripts/migrate_chat_uploads_layout.py --apply --upload-dir ./data/chat_uploads --path-map /app/data=./data --quarantine-orphans`.
4. Re-run `scripts/vet_worker_smoke.sh`, `SVAROK_DATA_DOMAIN_KEYS=accounting,security bash scripts/demo_data_access_smoke.sh`, and one manual upload check to confirm `<domain>/quarantine → <domain>/vetted`.

## Final hardening checks (2025-12-17)

### stored_path exposure audit

| Endpoint / payload | Scope | stored_path present? | Notes |
| --- | --- | --- | --- |
| `/chat/upload`, `/chat/profile`, `/chat/history`, `/chat/send`, `/chat/sessions/*` | Authenticated users | **No** | `_serialize_chat_file` and `_serialize_chat_history_message` omit filesystem fields; verified via code search (`services/gateway/api.py` lines 6570-6660, 6760-7095) and UI bundles (`services/gateway/ui/static/chat-console.js`, `admin-console.js`). |
| Ops/admin HTML (`/ui/ops`, `/ui/admin`) | Basic auth (ops/service) | **No** | Templates consume the same REST payloads and never read `stored_path`. |
| `/internal/tools/chat-file/load` | `X-Service-Token` only | **Yes** | Explicitly returns `stored_path` for ops debugging (`services/gateway/api.py:6833-6853`). |
| `/internal/tools/chat-files/load` | `X-Service-Token` only | **Yes** | Bulk loader exposes `stored_path` alongside `content_b64` for tool invocations (`services/gateway/api.py:7372-7379`). |
| `/internal/tools/chat-files/guard`, `/internal/tools/chat-file/vet` | `X-Service-Token` only | **No** | Only expose vet status metadata. |

Conclusion: `stored_path` is confined to authenticated internal tooling. Public APIs, UI payloads, and `/chat/history` responses remain path-free.

### Move + path safety

- Added `_ensure_path_inside_chat_upload_dir` guard so any computed quarantine/vetted targets are resolved and verified to reside under `CHAT_UPLOAD_DIR`. Path traversal via crafted domain keys now raises `ChatUploadPathError`, and `/chat/upload` returns `400 invalid_data_domain` instead of writing stray files.
- `_move_chat_file` now traces every branch and is idempotent:
  - source missing + destination already vetted ⇒ success/no-op with log `chat_file_move_target_already_present`.
  - duplicate source/destination (same size/content) ⇒ source removed, dest kept.
  - conflicts where destination differs ⇒ deterministic `FileExistsError`.
  - destination always verified inside base dir.
- Vet completion handler now recovers if DB already points to vetted path but bytes are still in `<domain>/quarantine/`: it relocates the orphaned file and logs `chat_file_storage_recovered`. If both locations are missing, vet job now marks the row `vet_status=error, vet_reason=file_missing`.

### Tests & chaos smoke

- Unit tests: `pytest --override-ini addopts="" tests/unit/gateway/test_storage_helpers.py`
  - ✅ `_chat_file_paths` rejects escapes outside `CHAT_UPLOAD_DIR`.
  - ✅ `_move_chat_file` covers “old→missing/new→exists” (noop), regular move, and duplicate cleanup.
- Smokes:
  - `bash scripts/vet_worker_smoke.sh`
    - `file_id=e9155a44-a6fc-4444-9f6b-13e7653b312e`
    - `vet_trace_id=f64ca55d-13cc-4169-97fb-90a5a47bb237`
    - `chat_trace_id=d76ac3d6-7592-4a7c-a1b3-3916bc1f2c39`
    - Chaos step re-invoked `/internal/tools/chat-file/vet` and confirmed the blob stayed in `/vetted/`.
  - `bash scripts/demo_data_access_smoke.sh`
    - accounting: `file_id=0418802d-e64a-43a6-8a7a-c960e18f6117`, deny trace `76f37746-599f-4682-b2dd-62289f3edc18`, allow trace `f321f145-ab27-4c90-9750-ec6decbfaee8`.
    - security: `file_id=827578fe-c04d-4296-892b-bab20e4ddd98`, deny trace `c4073270-6bf9-4309-bd57-99e0cf7a0a14`, allow trace `af18c361-79c2-4ff3-b2f3-2975175374fb`.

### Chaos smoke changes

- `scripts/vet_worker_smoke.sh` now accepts `VET_SMOKE_CHAOS` (default `1`). After the first vetted_ok run it:
  1. Pulls the vetted file bytes via `tool_chat_file/load`.
  2. Calls `tool_chat_file/vet` again with the same payload to mimic retried jobs.
  3. Verifies `/chat/history` still reports `vet_status=vetted_ok` and (when visible) `stored_path` under `/vetted/`.
- Logs now differentiate standard move vs recovery, aiding ops when diagnosing duplicate vet attempts or worker restarts.

### Retention policy + tooling

- Added hygiene doc section (runbook “Chat Files & Vetting → Hygiene & Retention”) outlining quarantine lifetime, `_stale/` holding area, and ops procedure.
- New helper `scripts/prune_chat_uploads.py` (dry-run by default):
  - `python scripts/prune_chat_uploads.py --older-than-days 45` → reports stale counts per domain.
  - `... --apply` → moves matches into `CHAT_UPLOAD_DIR/_stale/<domain>/` for manual review; nothing is deleted automatically.

All changes are limited to the gateway helper + docs/tests/scripts; API contracts remain intact.

## Release polish (2025-12-17)

- **Chaos smoke default**: measured `scripts/vet_worker_smoke.sh` with `/usr/bin/time` — fast run (`VET_SMOKE_CHAOS=0`) completes in **2.97 s**, chaos run takes **5.09 s** (dev stack, file ids `23e74fe7-9d95-4e1f-a988-ed175454627a` vs `2f1c1bc3-a257-4570-9db7-d4e407f52051`). Default now `VET_SMOKE_CHAOS=0` to keep CI-friendly latency; `make smoke-chaos` re-enables the retry sequence when needed.
- **Make targets**: `make smoke` (fast vet smoke + `demo_data_access_smoke`), `make smoke-chaos` (same with chaos), `make prune-report`, and guarded `PRUNE_CONFIRM=1 make prune-apply`. Docs (`docs/testing/how-to-run.md`, `docs/runbooks/svarok_ops.md`) describe both speeds (≈3 s vs ≈5 s) and the maintenance commands.
- **Stored path visibility enforcement**: new tests (`tests/unit/gateway/test_storage_visibility.py`) assert that `_serialize_chat_file` / `_serialize_chat_history_message` never emit `stored_path`, while `tool_chat_file_load` now guarantees `stored_path` in both duplicated endpoint definitions. This codifies the “internal only” policy from the table above.
- **Multi-tenant audit**: `chat_files` schema only tracks `owner_actor_id` + `data_domain_id`; there is no `tenant_id`, and `CHAT_UPLOAD_DIR/<domain>/...` mirrors that single-tenant layout. `prune_chat_uploads.py` therefore operates on the shared tree, with destructive actions gated behind `--apply` and the new `PRUNE_CONFIRM=1 make prune-apply` wrapper.
- **Smokes/tests**:
  - `make smoke` → vet file `71fa6734-801a-4875-bdbf-e0e3103ae3b1` (trace `fab94fb5-02a6-4576-90ef-f61238ebdb32`), accounting deny trace `38ef5f0a-126f-4d58-9218-feaf51ebcc06`, security deny trace `04dcd39c-33f2-4934-8989-10b26ead41a8`.
  - `make smoke-chaos` → vet file `749b6e2e-9721-4678-8533-2c9e35aaa5bc` (trace `749d3398-010b-49eb-aa97-9b4c9833c85a`), accounting deny trace `564134b6-868a-48e3-9137-a4f5d6f2fa26`, security deny trace `49d6c6a5-bada-4b79-84c7-568af9fdad67`.
  - `pytest --override-ini addopts="" tests/unit/gateway/test_storage_visibility.py`

Everything above keeps storage architecture unchanged while reducing day-to-day toil: fast default smokes, explicit chaos opt-in, documented maintenance shortcuts, and regression tests that prevent `stored_path` leaks.

## Admin data access UI (2025-12-17)
### Before
Текущая секция «Data access bindings» — одна узкая форма с двумя выпадающими списками и плоская таблица без поиска. Чтобы узнать «кто и к каким комнатам имеет доступ», приходится вручную перебирать акторов, выставлять фильтры и глазами искать строки, сортировки по актору или домену нет. В выдаче доступа минимум четыре клика (открыть Actor, выбрать его, открыть Domain, выбрать комнату, нажать Grant), revoke требует отдельного клика по строке и подтверждения alert, и легко промахнуться, потому что список не сгруппирован. UI никак не показывает связанных пользователей и не подчёркивает, что права наследуются через user.actor_id, поэтому админ переключается между панелями Actors/Users. На широких данных секция превращается в бесконечную таблицу без визуальных ориентиров, поэтому быстро оценить текущие комнаты или избежать ошибки невозможно.

### After: how to use new UI
1. В блоке «Data access» теперь двухпанельное рабочее место: слева строка поиска (по display_name и username) и сортировка (по имени / по числу комнат), справа — карточка выбранного актора с его actor_type, actor_id (копируется кнопкой) и списком связанных пользователей (username берётся через `/admin/users`).  
2. Под заголовком «Rooms» лежит список доменов, загружаемых через `/admin/data-domains`: generic всегда сверху и подсвечен как базовый, остальные сортируются по ключу. Для каждой комнаты есть тумблер Allow (ON/OFF). Клик по тумблеру делает `POST /admin/data-access` (grant) или `DELETE /admin/data-access/{id}` (revoke). В доменах hr/security/accounting revoke просит подтверждение, а массовая кнопка «Revoke all (кроме generic)» удаляет все Allow биндинги кроме generic, тоже с confirm.
3. Состояния видны сразу: при загрузке показываются Placeholder’ы, во время grant/revoke тумблер уходит в режим “Saving…”, ошибки выводятся через toast, а при успехе счётчик комнат (Rooms: N) и карточки обновляются за счёт пересчёта локальных индексов плюс фонового `GET /admin/data-access`.
4. Ниже есть collapsible «All bindings» таблица (по умолчанию свёрнута), в ней фильтры Actor/Domain/поисковая строка. Таблица показывает тот же `/admin/data-access` список, что и раньше, но теперь служит для аудита и точечного revoke (кнопка в строке).  
5. Напоминание «доступ назначается актору; users наследуют через user.actor_id» теперь встроено в подсказку и блок Linked users, поэтому админ видит, какие логины получат права, не уходя в соседнюю вкладку. Старая форма с выпадающими списками удалена: все действия поверх существующих эндпоинтов, без изменений бэкенда.

## Internal chat-file loader dedupe (2025-12-17)

- **До:** в `services/gateway/api.py:6913-6947` и `7012-7046` жили два отдельных `@app.post("/internal/tools/chat-file/load")` обработчика с идентичными шагами (одинаковый `sa.select(...)`, `_serialize_chat_file`, чтение `stored_path`, возврат `stored_path` + `content_b64`). Поддерживать приходилось оба блока и дважды регистрировать один и тот же путь.
- **После:** добавлен общий `_load_internal_chat_file(...)`, единственный роут вызывает его напрямую, второй дублирующий блок удалён. Контракт не тронут: internal tools по-прежнему получают `stored_path`/`content_b64`, публичные сериализации остаются без путей.
- **Верификация:** `pytest --override-ini addopts="" tests/unit/gateway/test_storage_visibility.py` (обе проверки `stored_path` проходят) и `make smoke` (последний ран: `file_id=593b3988-a6b9-46f5-97ea-c26d09e6893c`, `vet_trace_id=4757a2c0-0d9e-4e85-879e-1fd009274034`, `chat_trace_id=a6a32f6c-7152-48ce-be58-c592a5da67e8`, loader вернул `stored_path=/app/data/chat_uploads/generic/vetted/593b3988-a6b9-46f5-97ea-c26d09e6893c_vet-smoke.txt`; доменные смоуки accounting/security тоже зелёные).

## Chat UI domain transparency (2025-12-17)

- **Screenshot/Scenario A (fallback)**: actor has `domains=["generic","accounting"]`, persona `security_analyst`.
  - Visible persistent banner: “Персона «…» рекомендует домен «security», но у этого актора нет доступа. Файлы будут загружаться в «generic». …”
  - Attach area shows: `Active domain: generic (fallback from security)` (with tooltip about Admin → Data access bindings).
  - Attachment chip (before Send and after upload): `domain: generic` + `fallback` badge.

- **Screenshot/Scenario B (no fallback)**: same actor after granting access to `security` and refreshing `/chat/profile`.
  - Banner hidden.
  - Attach area shows: `Active domain: security`.
  - New attachment chip shows: `domain: security` (no fallback badge).
