"""Required core coverage for the top-level pytest suites run through Make."""
import json
from pathlib import Path

import pytest

REQUIRED = {
    'tests/test_monitor.py::test_runtime_admin',
    'tests/test_series_tools.py::test_large_plan_cold_warm_and_replay',
    'tests/test_series_tools.py::test_upgrade_replays_original_result_and_isolates_cache',
    'tests/test_series_tools.py::test_upgrade_replans_only_after_explicit_preflight',
    'tests/test_series_tools.py::test_legacy_running_request_requires_abandoned_lease',
    'tests/test_series_tools.py::test_background_revocation_does_not_commit_late_input',
    'tests/test_dameng_aggregate_cache.py::DailyRecheckTests::test_expired_unchanged_profile_requires_rebuild',
    'tests/test_slice_certainty.py::test_no_false_absence_or_drift',
    'tests/test_dictionary_batch_regression.py::test_joint_receipt_preserves_binding_pages_and_evidence',
    'tests/test_reconciliation_scope.py::test_unverified_or_missing_basis_blocks_exact_use',
    'tests/test_dynamic_slice.py::test_business_series_resolves_two_objects_without_reading_measurements',
    'tests/test_semantic_slice_v2.py::test_substation_jurisdiction_semantic_slice',
    'tests/test_semantic_slice_v2.py::test_national_substation_jurisdiction_semantic_slice',
    'tests/test_national_bus_query_engine.py::InterruptedMeasurementTests::test_interrupted_dispatch_requires_explicit_retry',
    'tests/test_slice_certainty.py::test_metric_continuation_cannot_auto_bind',
    'tests/test_dictionary_batch_regression.py::DictionaryBatchRegressionTests::test_every_keyword_page_is_recoverable_after_merge',
    'tests/test_investigation_binding.py::test_lost_response_cross_workspace_and_duplicate',
}
executed = {}


def pytest_collection_finish(session):
    missing = REQUIRED - {item.nodeid for item in session.items}
    if missing:
        raise pytest.UsageError('Missing core tests ' + ', '.join(sorted(missing)))


def pytest_runtest_logreport(report):
    if report.when == 'call' or report.failed or report.skipped:
        executed[report.nodeid] = report.outcome


def pytest_sessionfinish(session, exitstatus):
    if session.config.option.collectonly:
        return
    path = Path('runtime/validation/test-manifest.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(executed, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    if not exitstatus and any(executed.get(key) != 'passed' for key in REQUIRED):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
