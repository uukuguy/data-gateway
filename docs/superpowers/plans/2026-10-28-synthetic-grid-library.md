# Synthetic Grid Library Implementation Plan

> Implement approved design with subagent-driven-development and task review. Preserve all pre-existing changes; no broad commit.

**Goal:** A runnable synthetic national/regional/provincial library and eight business validation networks.
**Architecture:** Shared deterministic SQLite source, separate business scenarios, native production extraction/export, isolated offline launch and MCP self-description.
**Tech Stack:** Python, SQLite, pandapower, PyPSA, MCP, unittest.

## Global Constraints
No real data reads or remote connections. Synthetic only. Six core provinces at 800/1000/1200/2800/3200/5000 stations. One national, six regions, twelve companion equivalents, eight independent specialist cases. Never call a quick CI profile production scale. All baseline inputs explicit; no demo fallback. Distinguish steady-state DC equivalent, SOC time-series and AC PF capabilities.

## Task 1: Research library generator
- [ ] Implement scripts/synthetic_grid_library.py and scripts/build_grid_library.py with deterministic build(root, profile="research", seed=20261028), validate(root), catalog manifest and per-scope operating cases.
- [ ] tests/test_synthetic_grid_library.py checks hierarchy, shared identities, exact sizes, deterministic files, electrical parameter coverage and extraction.
- [ ] Full research build; six provinces plus regional/national cases solve with native engines; fix discovered extraction performance bottlenecks with regressions.

## Task 2: Eight business specialist cases
- [ ] Implement scripts/synthetic_specialists.py and validation runner using reusable source writer from Task 1.
- [ ] Tests independently check expected diagnostic/physical effects. Baseline and isolated variants cover all eight business purposes; use native numerics and explicit optimization/SOC where required.
- [ ] Generate catalog with actual counts and provenance, engine capability matrix, expected assertions and reference evidence.

## Task 3: Offline discovery and integration
- [ ] Extend scripts/serve_offline.py with research/specialist fixture families, deterministic provenance validation, persistent isolated state and MCP resources catalog/scenario.
- [ ] Ensure synthetic custom hierarchy works through source_scope without presenting real region names as synthetic identity.
- [ ] Add actual MCP discovery/export tests and retain old offline protections.

## Task 4: Verification, review and local operation
- [ ] Run relevant regression suites and full generated dataset calculations; preserve results under runtime/synthetic-grid-library-*.
- [ ] Review changes against approved spec and fix findings.
- [ ] Publish reproducible usage/evidence and update project state/index; launch verified local synthetic model service and test actual MCP access.

## Progress
Plan approved in conversation; implementation in progress. Old six micro fixtures remain regression-only, not official provincial suite.

## Task 2b: Business companion data and analysis themes
- [ ] Add scripts/synthetic_business.py with deterministic companion tables using existing model IDs, full summer 15-minute aggregated series and bounded device week, explicit schema/units/window/source/quality.
- [ ] Wire into unified build and immutable validation, configure existing operation series/statistics and generic table/SQL access, support native weather/resource/transfer services where schema contracts match.
- [ ] Add tests/test_synthetic_business.py and scripts/validate_synthetic_business.py proving joins, supply-demand balance and seven theme scenario expected conclusions through actual gateway reads; no model calls.
- [ ] Write Chinese sample analysis report from synthetic evidence and theme catalog with data dependencies, formulas, limitations and what-if changes.
