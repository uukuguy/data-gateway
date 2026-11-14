# Service Bus Investigation Implementation Plan

> **For agentic workers:** Use subagent-driven-development for independent implementation tasks; coordinator integrates and reviews. Existing dirty worktree must be preserved; no blanket staging or commits.

**Goal:** Implement composable server-side bus investigation tools and Capstone long-running execution guidance.
**Architecture:** Host owns generic bounded artifact/job storage; bus provider owns source queries and deterministic analytics; Capstone coordinates separately authorized directory/query MCPs.
**Tech Stack:** Python standard library, existing Pydantic/MCP registry and unittest. No new network dependency.

## Global Constraints
- Intranet disconnected. No remote access/deployment. Existing running release stays isolated until acceptance.
- Reuse epri-service-bus; replace six legacy registrations with six new groups without changing other providers.
- No arbitrary code/SQL, DB fallback, silent interpolation, unbounded scans, causal or live-data claims.

## Tasks
- [x] Host runtime: src/data_gateway/analysis_store.py; immutable bounded artifact store and persisted resumable job state, namespace isolation; tests/test_analysis_store.py. Interfaces Store(root, namespace), put(kind,data,parents=[])->ref; get(ref,kind=None)->document; job creation/read/update under exclusive lock. Test namespace rejection, corruption, size limits, cancellation and restart handling.
- [x] Analytics: providers/epri-service-bus/src/epri_service_bus/analytics.py, tests/test_bus_analytics.py. Pure run(operation,datasets,options)->{kind,rows,metadata}; dataset normalized rows object_id/time/value/valid; cover zero/null, duplicate/conflict, alignment, summary, comparison, events, similarity, contribution, quality, selection.
- [x] Provider execution: investigation.py and implementation.py; preflight/fetch/page normalization, immutable refs and whitelist plans, explicit advance/cancel; test through fake source and MCP.
- [x] Contracts: scripts/build_bus_investigation_contracts.py produces six validated schemas from actual entrypoints; default source replacement; preserve database definitions; adjust tests with changed inventories.
- [x] Capstone guide and skill examples: exact contracts, runnable sequences, evidence ledger, checkpoints, branch management, bounded investigation/stop/recovery criteria; no modifications to Capstone runtime.
- [x] Review/fix, full tests, installed-wheel MCP acceptance, rebuild original local provider registration with backup and policy preservation only after all checks. Record unavailable live-source state.

Verification commands: .venv/bin/python -m unittest discover -s tests -p 'test_bus_*.py' -v; .venv/bin/python -m unittest discover -s tests -p test_analysis_store.py -v; .venv/bin/python -m unittest discover -s tests -v; uv build --offline. Additional actual MCP acceptance uses fake bus transport and explicit synthetic provenance, not the business SQLite as a bus substitute.

## Approved exploration supplements and BI research (2026-11-06)
- [x] Research official BI guidance and original papers; synthesis in docs/research/2026-11-06-BI实践与服务总线探索设计.md. Cost-first source calls; no assumption of SQL pushdown.
- [x] Explicit query planning and coverage ledger with source fingerprint, measurement chunk budgets and unknown source costs.
- [x] Half-open bucket overview with peak preservation and explicit off-grid samples.
- [x] Bounded representative/RMS neighborhood profile; nonoverlapping support, rare unknown when incomplete.
- [x] Four new bindings: 24 bus tools total; installed-wheel real MCP synthetic transport 38 calls; existing business SQLite 24 calls passed unchanged.
- [x] Final regression and local-only registration update; real intranet availability and performance remain unverified.
