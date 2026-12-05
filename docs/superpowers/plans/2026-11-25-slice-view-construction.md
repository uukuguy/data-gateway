# Guided Slice View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or execute this plan task-by-task in the current session. Steps use checkbox syntax for tracking.

**Goal:** Build one reusable view for provincial grid measurements from a business request in Capstone, with guided choices and bounded execution.

**Architecture:** Keep provider discovery and execution behind published native tools. Store the view definition, draft revisions, and sample evidence independently. Feed Capstone typed decisions and replayable actions through MCP.

**Tech Stack:** Python, MCP, pytest, SQLite, existing national-bus task tools, Capstone local-dev.

## Global constraints

- Preserve old view definitions and normal tool entry points.
- Use an explicit object, metric and window for data probes. Construction must not count or scan a full source table.
- Keep user decisions in business terms. Carry internal references in action arguments.
- Apply published-tool and current grant checks at discovery, save, run and continuation.
- The baseline contains uncommitted slice work. Before code changes, inventory that work and preserve it in the execution checkout. Do not start from HEAD alone or stage unrelated changes.
- Source specification: `docs/superpowers/specs/2026-11-25-slice-view-construction-design.md`.

### Task 1. Require and bind runtime and sample parameters

**Files:** `src/data_gateway/derived_trial.py`, `src/data_gateway/server.py`, `tests/test_derived_trial.py`.

**Contract:** New definitions declare typed parameters with requiredness, lookup action and target. Use required `province_ref`, `start_time` and `end_time` for provincial series. Use a separate sample-parameter payload for validation. Keep legacy argument handling in the existing entry points.

- [ ] Add tests for two province references on one ID, missing province with zero source calls, and two successful samples that produce the same definition ID. Cover record filters on fields outside the projection.
- [ ] Run `uv run pytest tests/test_derived_trial.py -q` and confirm the new cases fail for the expected reasons.
- [ ] Add binding before any provider execution. Validate referenced object type and membership through existing discovery. Resolve the fixed metric against that object with the native binding. Validate required values before compiling conditions.
- [ ] Expose runtime Schema and discovery calls through view detail. Keep sample values outside identity and runtime defaults.
- [ ] Rerun the test file and commit the scoped change.

### Task 2. Resolve sources and check plans without reading data

**Files:** `src/data_gateway/derived_trial.py`, `src/data_gateway/server.py`, `providers/grid-database/src/grid_database/database/exploration.py`, `tests/test_derived_trial.py`.

**Contract:** Bound requests resolve to either a selected source and native plan, a structured decision, or a scoped gap. Plan inspection may read metadata and query plans. It must not execute the record query.

- [ ] Test single compliant source, differing sources, explicit fallback, no candidate, and selection across different provinces. Test that plan-only preparation sends no data reads, and that a short sample binds object, metric and time.
- [ ] Reuse metric source discovery and native provider plans. Keep window evidence separate from catalog presence. Compare only documented source semantics. Retain selected binding revision in the plan receipt.
- [ ] Route database records through `prepare_data_query` and `execute_data_query(expected_query_ref=...)` where their contract covers the query. Use the native object-series path for unpacking wide tables. Use the national provider's native plan or task path.
- [ ] Preserve timeout and missing-data reasons in validation receipts. Return a runnable narrower action where known. Reproduce the original SQLite wide-table sample and inspect the bound query plan.
- [ ] Run `uv run pytest tests/test_derived_trial.py tests/test_national_bus_provider.py -q` and commit the scoped change.

### Task 3. Make guided drafts resumable

**Files:** create `src/data_gateway/slice_drafts.py`; modify `src/data_gateway/server.py`, `src/data_gateway/derived_trial.py`, `tests/test_derived_trial.py`.

**Contract:** Preparation can start with a business query. The receipt provides draft reference and revision, confirmed conditions, decisions with choice actions, gaps and next action. Save accepts a reviewed revision and optionally its live validation reference.

- [ ] Test missing business information, ordered decisions, retry with the same answer, stale revision, cross-scope rejection, source choice reopening after changed granularity, save without a sample, validation expiry and repeated save.
- [ ] Persist revisions atomically under the existing state directory. Use server-side scope and revision checks. Give available choices business labels, evidence, and callable actions. Carry the sampled data scope separately from the intended scope.
- [ ] Carry the draft reference from prepare through validate and save. Keep sample status and structural validity visible in list and describe. Support authorized archive and retain historical references.
- [ ] Run `uv run pytest tests/test_derived_trial.py -q` and commit the scoped change.

### Task 4. Page stable results and continue native tasks

**Files:** `src/data_gateway/server.py`, `src/data_gateway/derived_trial.py`, `tests/test_derived_trial.py`, `tests/test_national_bus_provider.py`.

**Contract:** A bounded page returns an executable continuation. Bind it to view revision, parameters, provider and source revision, ordering and position. National tasks return native continuation actions.

- [ ] Test two stable pages, a nonunique sort, changed criteria, changed source version, unauthorized continuation, boundary rows and cross-year partial coverage.
- [ ] Split first-page preview constraints from normal execution. Push allowed limits, filters and time bounds into the selected adapter. Reuse native cursor or offset where stable and preserve result provenance. Return the supported window or task mode when stable paging is unavailable.
- [ ] Run `uv run pytest tests/test_derived_trial.py tests/test_national_bus_provider.py -q` and commit the scoped change.

### Task 5. Verify Capstone guided construction

**Files:** `docs/validation/pumped-storage-data-slices.md` and Capstone contract integration only where the live client fails to preserve decisions or actions.

- [ ] Publish the candidate to an isolated gateway instance. Confirm the new schemas and guidance through MCP before connecting Capstone local-dev.
- [ ] Replay the request for a reusable provincial view. Record each user decision, which fields the gateway bound, and where the client used a supplied action. Expect no request for a table name, column name or raw source ID.
- [ ] Test Beijing and Jiangsu from the same saved revision, a changed window, live page continuation, new-session discovery, draft resume, empty windows, ambiguous sources and bounded timeout recovery. Preserve evidence that omitted requirements do not query data.
- [ ] Verify the national path with simulated native tasks. Record actual intranet coverage separately when reachable.
- [ ] Record evidence and remaining limits in the existing validation document. Run the affected regression suites and confirm the final diff contains only intended files.
