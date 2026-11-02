# Synthetic suite integration review

Reviewed current source only: suite/business generators, offline launcher/resources, configurable model discovery and its service wiring. No real data/runtime exports/network accessed; previously passing suites were not rerun. No implementation modified.

## Findings

- **P1 — Advertised topology tool rejects discovered scopes.** `src/data_gateway/network_models.py`, `NetworkModels.view()` still passes every public string through `resolve_region_scope(scope_id)`. New discovery returns `source-grid:<ID>`, which is handled by `_arguments()` for inspection/build but is not a registered regional alias. `capture_generation()` also resolves raw string scopes through the regional resolver. Thus the detailed discovery's `topology_views` route is unusable for the new catalog scopes. Normalize explicit source references for this path using the same validated identity handling as build/inspect; add a synthetic test that takes a discovered scope into `get_network_topology_view`.

- **P2 — Discovered profile and omitted-argument behavior differ.** `_configured_scopes()` publishes each entry's selection profile, but `_arguments()` defaults every `source-grid:` scope to `provincial`. A catalog entry advertising `station` can therefore be filtered differently when a consumer follows `next_actions` (only `scope_id` required). Either use the configured profile as default, or advertise the actual default and explicitly require passing the desired profile. Test discovery→inspect with no profile override.

## Prior findings resolved

- `synthetic_mcp.configure()` now only attaches optional context. It no longer replaces a gateway method; general discovery preserves formats dictionaries, native light/detail fields and standard published tool schemas. Additional MCP resources are optional fixture metadata, not new required tool schemas.
- Maintenance withdrawal is distributed across generator capacities; per-unit availability and proportional dispatch now reflect those withdrawals. The business test includes four generators per province, so the previously impossible withdrawal is exercised by accounting checks.
- Background forecast/wind drivers use absolute time; comparison output uses a shared window; explicit scenario changes disclose reduced renewable availability. Accounting reports add SOC recurrence, forecast chronology and unit limits, and no longer claim full completion.
- Native grid histories retain sixty minute slots with disclosed zero-order hold from authored quarter-hour signals. Native weather and market tie-line plan tables retain established field names; remaining `SYN_*` tables remain explicitly synthetic extensions. This is evidence for those paths, not all-domain parity: plant/storage-unit/line-end native series and resource subtype coverage require their own data/tests before being claimed.

## Trust boundary and evidence limits

Suite validation regenerates canonical data from bounded builder parameters and compares all expected file sizes/hashes, rejecting symlinks and unexpected regular files. Although the reusable validator permits a `.cache` subtree, the offline research launcher refuses pre-existing fixture caches and redirects runtime model/statistics caches outside the fixture. Optional case resources use a precomputed filename whitelist, not caller paths. Fresh supervisor-owned state remains essential; the public child marker is not an adversarial security boundary.

Seven business themes are still declared use cases, not seven independently completed engineering validations. SOC and accounting assertions do not establish N−1 security, production-schema completeness, or all-scenario power-flow convergence. Preserve these distinctions in the final delivery.

## Focused follow-up status

Both findings above are resolved by source inspection. `view()` now uses `_arguments()` to normalize source-grid identity and selection profile, and capture generation accepts either the normalized object reference or public source-grid string. `_arguments()` inherits a matching configured catalog profile before applying an explicit caller override. `tests/test_synthetic_suite.py` now asserts the catalog's `station` default and calls the actual topology view with a discovered source-grid identity. The coordinator is running the suite; this follow-up did not rerun it and does not assert its outcome. No remaining blocker identified in these focused fixes.
