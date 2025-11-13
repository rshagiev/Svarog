# Policy Store Test Fix Notes

## Current Breakages

- `tests/unit/leshiy/test_policies_module.py` – both tests still create `policy_versions` rows with string `policy_id` keys. After v1 schema the loader expects UUID `policies.id` + FK in `policy_versions`, so the query never finds the in-memory rows and `load_policy()` falls back to JSON files.
- `tests/unit/leshiy/test_policies.py` – similar assumptions about file-backed presets (`policy_id` instead of new `policy_key` convention). Needs to exercise `policy_loader.normalize_policy_key` semantics and the new metadata fields.
- `tests/unit/svarok/test_replay_format.py::test_policies_endpoint_lists_versions` – fixture still seeds `policy_versions` without a `policy_key` join, so `/policies` returns `policy_key=None`.
- Multiple e2e flows (`chat_file_vet_flow`, `chat_text_guarded_flow`, `ingest_low_contrast_docx`) fail because Leshiy/tools warn `policy_db_fallback_to_file`: the in-memory DB that backs tests isn't auto-populating `policies`/`policy_versions` or invalidating loader cache after admin mutations.
- Coverage fails purely because the suite aborts early; once the above are fixed, coverage should climb back above 90%.
- Unit suite currently dies inside `tests/unit/leshiy/test_docx_hidden_rules.py` (and friends) because their bespoke `leshiy_store` fixture does **not** seed policies or refresh the loader – `vet_document` raises `policy_not_initialized`. These fixtures need to reuse the shared seeding helper or call `leshiy_api._refresh_policy(..., use_db=True)` after populating the fake DB.
- Even after filling the DB, `policy_loader` caches the first snapshot (file fallback) unless we call `invalidate_policy_cache()` when admin endpoints activate a new version or before DB-backed tests (unit + e2e). Without cache invalidation we still read stale file policies.

## Fix Strategy Snapshot

1. Update `tests/conftest.InMemoryDB` seeding helpers so `policies` rows carry UUIDs and `policy_versions.policy_id` stores UUIDs as well. The select helper should return `policy_key` when joining.
2. Patch `tests/unit/*` fixtures to use the new schema: insert into `policies` first, then `policy_versions` with matching UUID.
3. Ensure `policy_loader.load_policy()` accepts either provided session or `session_factory`. Once DB rows exist and cache invalidated, `LoadedPolicy.source` becomes `db` and metadata (version_id, key) is available.
4. After admin activation endpoints run, invalidate the policy cache so subsequent tool invocations pick up the new version.
5. Add test coverage for the admin endpoints + UI flow to lock in the behavior.
6. Refactor the standalone Leshiy fixtures (`tests/unit/leshiy/test_docx_*`, `test_zero_width_rules.py`, `test_docx_zip_bomb_guards.py`) to call the same policy seeding + `_refresh_policy` routine used in `in_memory_db`. Otherwise `vet_document` will continue to throw `policy_unavailable`.
7. After the above changes, re-run key suites **without** `--no-cov` to validate coverage (`pytest tests/unit/leshiy -q`, `pytest tests/e2e -q`, then full `pytest -q`). Coverage currently fails only because the main run aborts early; once green, it should exceed 90%.

With these notes a follow-up agent can focus on updating the fixtures/tests and wiring the cache invalidation.
