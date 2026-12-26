import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
const {inspectNationalFeatureReceipt} = await import(pathToFileURL(process.argv[2]));
const receipts = JSON.parse(readFileSync(0, 'utf8'));
const [grid, partial, section, damaged] = receipts.map(daily_features =>
  inspectNationalFeatureReceipt({}, 'read_national_result', {},
    {status: daily_features.coverage === 'complete' ? 'ok' : 'partial', data: {daily_features}}, 'offline'));
assert.equal(grid.daily_features.is_single_day, true);
assert.equal(grid.daily_features.top_level.maximum, 59559.062);
assert.equal(grid.daily_features.top_level.minimum, 41980.37);
assert.equal(grid.daily_features.top_level.integral_power, 1216697.2372);
assert.deepEqual(grid.sgai_case_linkage.exact_peak_timestamps, ['2026-12-18T12:38:00+08:00']);
assert.deepEqual(grid.sgai_case_linkage.exact_valley_timestamps, ['2026-12-18T06:03:00+08:00']);
assert.equal(partial.daily_features.period_claim_admitted, false);
assert.equal(partial.sgai_case_linkage, undefined);
assert.equal(section.daily_features.extrema_mode, 'source_reported_only');
assert.equal(section.daily_features.source_reported_days[0].source_reported_min, -16.17);
assert.deepEqual(section.sgai_case_linkage.exact_peak_timestamps, ['2026-12-18T13:33:00+08:00']);
assert.deepEqual(section.sgai_case_linkage.exact_valley_timestamps, ['2026-12-18T00:06:00+08:00']);
assert.equal(damaged.daily_features.period_claim_admitted, false);
assert.equal(damaged.daily_features.source_reported_days[0].source_reported_max_time.beijing_iso, '2026-12-18T13:33:00+08:00');
assert.equal(receipts[3].case_candidates.length, 1);
assert.equal(receipts[3].case_candidates[0].scope, 'transmission_section_active_power');
console.log('Capstone receipt replay passed: grid, missing day, signed section');
