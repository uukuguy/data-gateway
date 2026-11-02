# Confidential Offline Development Implementation Plan

**Goal:** Run synthetic MCP development without opening any real source or shared cache.
**Architecture:** Reuse the deterministic fixture builder and production gateway adapters. An offline launcher generates fresh state in a private temporary directory and accepts no source configuration. Only loopback HTTP or stdio is exposed; existing bearer authentication is retained. No LLM client is invoked.
**Tech Stack:** Python, unittest, MCP.

## Constraints
Never read real databases, runtime exports or reports. Never delete existing artifacts. Existing real services require a separate controlled migration because their authentication and launch ownership cannot be inferred safely.

## Tasks
- [x] Add failing tests for synthetic provenance, deterministic oracle and conflicting samples.
- [x] Extend `scripts/build_agent_fixture.py` with a current-window oracle and a conflicting duplicate dataset.
- [x] Add `scripts/serve_offline.py`: generate unique temporary state, explicitly select generated config, preserve token, reject arbitrary config and external bind addresses.
- [x] Exercise real MCP stdio discovery, statistics and cache against this entrypoint; exercise SQL offset pagination over a real database MCP session.
- [x] Document developer command and internal Dameng acceptance boundary.

## Acceptance boundary
Synthetic local adapters validate MCP contracts and statistics, not Dameng SQL dialect, production scale, or business semantics. Internal operators must run read-only Dameng acceptance inside the confidential environment, reporting only pass/fail and structural diagnostics externally.

## Implemented expansion

- Database-shaped deterministic SQLite fixtures with small/medium/large profiles and immutable validation.
- Six synthetic model scenarios (three small, two medium, one large), separate model cache, bounded fault cases.
- Paired workbench supervision, token preservation, restricted child environment, model-analysis HTTP rejection, and Python socket/DNS/datagram guards.
- Actual stdio and paired HTTP tests, SQL pagination, cache and oracle checks, forged manifest rejection and standalone HTTP authentication regression coverage.
- Chinese operations guide in `docs/confidential-offline-development.md`; operational migration remains root agent responsibility.
