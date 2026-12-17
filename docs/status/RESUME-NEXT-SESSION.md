# Session Handoff

- **Handoff time**: 2026-12-17 21:02 CST
- **Git state**: `main` at HEAD (code `[ef28b50]` + plan/handoff docs commit), synced with `origin/main`
- **Network constraint**: **Intranet is currently unreachable** — do NOT touch `192.168.72.66` during Phase 1–3; all Phase 1–3 work is 100% offline using repository fixtures/snapshots (`docs/validation/live-operating-inputs-2026-10-26/measure-switch-generator.json`, etc.).

## 1. Deployed Instances (Before Next Task)

- **66 sanqu-trial (`192.168.72.66:18007` MCP / `18793` workbench)**: running `1.1.0-20261217-sanqu-trial-r4` (`84a50f8` / `source_revision=475e6ce909b1`, 40 tools, `readOnlyHint=True` on `analyze_national_measurement_series` / `prepare_national_measurement_query` / `sample_national_measurement_windows`). Does **NOT** yet include `[ef28b50]` (saved for next release after Data Atlas Phases 1–3).
- **Local integration (`127.0.0.1:18001` MCP / `18787` workbench)**: running `20261217-national-align-opt` (`84a50f8`, `source_revision=475e6ce909b1`, 91 tools, `18021` & `18023` online).
- **Commit `[ef28b50]` already merged on `main` & verified offline** (`make test-fast` / `test-bus-access` / `test-wheel` / `offline-check` all passed):
  - `analyze_national_measurement_series`: operator aliases (`add`/`plus`/`sub`/`mul`/`div`), `aliases` / `inputs` / `terms` tolerance, `ALIGN_EXAMPLE` returned in `expected_format` on `ValueError`;
  - `_same_table_alternatives`: full multi-page local index scan (up to 10×200 pages) with modifier-stripped core-term scoring;
  - `_assert_object_ids_match_method`: blocks passing `0101\d{6}` grid IDs into non-`PwrgridConMeasure` device methods (`object_id_method_mismatch`, 0 bus calls).

## 2. Exact Next Task (Start Here in New Session)

Read and execute [`docs/design/2026-12-17-national-data-atlas-plan.md`](../design/2026-12-17-national-data-atlas-plan.md) (**Phase 1 → Phase 2 → Phase 3** purely offline):

1. **Read [`docs/design/2026-12-17-national-data-atlas-plan.md`](../design/2026-12-17-national-data-atlas-plan.md)** for full rationale, evidence, Data Gateway vs AKG boundary, `choice_points` schema, and phase specs.
2. **Phase 1 (Remove dogmatic `TABLE_NAME_ENG` gate)**:
   - Update `measurements.py` (`METHOD_OBJECT_CODE`, 4-level `_lookup_metric_definition` allowing `OBJ_ID` match with non-blocking `catalog_table_mismatch=True`), `operations.py` (`search_directory` `metrics` table filter `TABLE_NAME_ENG=? OR OBJ_ID=?`), and `dictionary_preflight.py`.
3. **Phase 2 (Built-in Data Atlas index)**:
   - Create `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/data_atlas.py` (`extract_metric_facets`, `resolve_object_locally`, `summarize_table_families`, `search_atlas_metrics`) and wire atomic generation rebuild into `directory_catalog.py` (`catalog.atlas()`).
4. **Phase 3 (Empirical binding atlas, `choice_points` contract & unified entry)**:
   - Create `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/binding_atlas.py` (`observed_metric_atlas` table in `queries.sqlite3`, `record_observation`, `lookup_object_metric_bindings`, `backfill_from_existing_jobs`, `build_data_source_choice_point`), hook `measurements.py` writes, upgrade `business_navigation.py` (`discover_national_bus`) to emit `choice_points` + ready concurrent `next_actions`, keep Option A (no new MCP tool bloat), sync `implementation.py`, `parameter_guidance.py`, `self_description.json`, `release_check.py`, and regenerate all 6 `contracts/*.json`.
   - Create `tests/test_national_data_atlas.py` using repository metadata snapshots, update Phase 1 impacted tests (`test_national_bus_provider.py`, `test_national_agent_guidance.py`, `test_dictionary_ooxml.py`), run `make test-fast && make test-bus-access && make test-wheel && make offline-check`, and update local integration `18001` (migrating `active.json` single-tool revision if schema changed).
5. **Phase 4 (Deferred until intranet reconnects)**:
   - Sample 15–30 real queries from `dky3-dev / dky3-stable` (especially space `f5643e66`) to validate Data Atlas hit rate (> 90% target), build & deploy `linux/amd64` to `192.168.72.66:18007` with `backfill_from_existing_jobs()`, and benchmark Capstone end-to-end rounds (target `<= 5` rounds).
