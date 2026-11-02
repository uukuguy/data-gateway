# Synthetic business review

Read-only source review of `scripts/synthetic_business.py`, its test, and the approved business specification. No real datasets, reports, MCP, or network accessed. Existing passing tests were not rerun. Implementation not modified.

## Findings

- **P1 — Maintenance contradicts device capacity and dispatch.** In `synthetic_business.py` around lines 105–116, each generator receives `0.85 * scale / generator_count` capacity, but the first generator alone receives a `0.30 * scale` withdrawal. With three or more generators, withdrawal exceeds that device's declared capacity. Around lines 187–190, available capacity and production are nevertheless distributed equally to every generator, including the supposedly withdrawn device. Allocate withdrawal across actual devices, derive each unit's availability from its events, and aggregate those availabilities to the grid. Add a multi-generator test proving event withdrawals do not exceed capacity and unit availability reconciles to events/grid totals. Current one-generator test cannot detect this.

- **P1 — Scenario comparisons mix windows and uncontrolled variation.** Lines 137–139 generate 92 baseline days but seven variant days; `analyze()` lines 231–234 compares whole-scenario energy sums and peaks without a common window. Wind and forecast error use scenario-relative `step` (lines 161–164), so even matching timestamps have different background wind/error in baseline versus variants. Outage additionally reduces renewable availability by 45% without its own stated weather event. Compute matched-window contrasts, derive common drivers from absolute timestamps, and enumerate intentional changed assumptions. Outage versus mitigated already shares timestamps and background assumptions and is a valid intervention contrast.

- **P2 — Acceptance completeness is overstated.** `analyze()` marks `complete` after only aggregate power balance, SOC bounds, and transfer arithmetic. It does not check SOC recurrence/power bounds, forecast lead time, foreign-key joins, unit-to-grid reconciliation, hierarchy totals, common-window contrasts, or seven theme-specific expected outcomes. The test checks theme count and only a few scenario outcomes; it does not establish seven-theme acceptance. Either label this result narrowly as accounting checks or add explicit independent checks and per-theme evidence/status.

## Confirmed properties and limitations

- Forecast issuance is previous-day noon, before every target interval; the forecast formula uses actual demand plus deterministic error and should be described as simulated forecasts, not demonstrated predictive skill.
- SOC recurrence has correct charge/discharge efficiency signs and 0.25-hour integration. Daily charge/discharge energy returns to initial SOC; reported SOC is the end-of-interval value although timestamps denote interval starts. State that convention explicitly and independently test recurrence.
- Transfers conserve send = receive + loss. Aggregated net imports include internal transfer losses, so national accounting remains balanced without double-counting transfer loss as local grid loss.
- Generator and storage station identities come from model tables; planning capacities and transfers are explicitly distinguished from physical nameplates and verified AC paths.
- Limits correctly disclose hourly unit detail for only each scenario's first week, aggregate transfer contracts, synthetic losses, and absence of N−1 verification. Baseline detailed units therefore cover June 1–7, not the July variant comparison week; provide July detail too if unit-level causal comparisons are promised.
- No new external-data or external-model access was found in this companion module. It expects a fresh builder-owned root; callers remain responsible for ensuring that precondition.
