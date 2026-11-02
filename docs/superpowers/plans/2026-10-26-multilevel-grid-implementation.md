# Multi-level Grid Implementation Plan

**Goal:** Publish 10 model entries and opt-in v2 frozen overview/drilldown data usable by Capstone.
**Architecture:** Keep v1 default. Capture directory membership with source records. Build display-only summary nodes/edges over the same capture; materialize grid/edge record memberships lazily in the frozen SQLite index. No Capstone edits.
**Tech Stack:** Python, SQLite indexes, FastMCP, unittest, existing local release scripts.

## Constraints

No invented connections, switch state or equivalents. national=500kV for composite/state_grid, regional=330kV otherwise; inherit selection on child requests. Source transaction consistency stays unverified. Existing dirty work preserved; no blanket commit.

## Tasks

- [x] Registry/capture: add MODEL_SCOPES/default_selection_profile in regions.py, use in network_models.py and network_model_source.py; capture grid records. Test 10 entries and combination one-source extraction with unittest.
- [x] Projection: new electrical_overview.py builds summary_nodes/summary_edges and target definitions from source records and source_structure. Test crossing/shared lines, unknown ownership, same-scope connections, no inferred electrical equivalent.
- [x] Frozen v2: electrical_views.py supports schema argument, independent summary streams, lazy grid/edge memberships and boundary records; validate children against parent membership and revision. v1 remains default and calculation v2 remains explicitly unsupported.
- [x] MCP: open adds view_schema; read adds summary streams; discovery exposes schema, targets and source-only applicability. Test FastMCP input and no source re-extraction on children.
- [x] Acceptance: sequential actual-source composite/state_grid captures, paginated overview, grid/station/device drilldowns and edge membership, common version and v1 regression. Publish v2 JSON schema and executable integration acceptance script.
- [x] Delivery: frozen local release, actual HTTP revalidation, tools/list export, Capstone response and durable checkpoint. Keep remote unchanged pending network.

Commands: `.venv/bin/python -m unittest discover -s tests -p 'test_electrical*.py'`; relevant registry/source tests; `scripts/validate_multilevel_views.py`; prepare_integration_release.py and integration_gateway.py. Failures retain explicit evidence; no success assertion on incomplete jobs.

Delivery: fixed local release20261026-09. Four upper scopes verified against actual SQLite HTTP; final fixed-release north_three/three_hua passed. Content baselines before/after bounded-window optimization match. P06 overall remains active; no remote/Dameng acceptance claim.
