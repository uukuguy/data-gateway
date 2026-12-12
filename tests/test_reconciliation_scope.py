"""Offline Q01 acceptance fixture. The formula is not a published business rule."""
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from data_gateway.evidence_scope import reconciliation_scope


def replay(payload):
    frozen = json.dumps(payload, sort_keys=True).encode()
    intervals = payload["intervals"]
    semantics = payload["unit"] == "MW" and payload["sample"] == "half_hour_average"
    complete = all(value is not None for value in intervals)
    scope = reconciliation_scope(retained_inputs=True, coverage=complete,
                                 row_identity=True, semantics=semantics)
    covered = (sum(Decimal(value) / 2 for value in intervals if value is not None)
               if semantics else None)
    return {"input_sha256": sha256(frozen).hexdigest(), "rule": "synthetic-q01/1",
            "missing_slots": [i for i, value in enumerate(intervals) if value is None],
            "covered_mwh": covered, "exact_reconciliation": scope,
            "difference_mwh": covered - Decimal(payload["reported_mwh"]) if scope["status"] == "verified" else None}


@pytest.mark.parametrize("sample,intervals,covered,difference", [
    ("half_hour_average", [100, 120], 110, -2),
    ("half_hour_average", [100, None], 50, None),
    ("instantaneous", [100, 120], None, None),
])
def test_frozen_sample_does_not_imply_snapshot(sample, intervals, covered, difference):
    payload = {"sample": sample, "unit": "MW", "intervals": intervals, "reported_mwh": 112}
    output = replay(payload)
    assert output == replay(json.loads(json.dumps(payload)))
    assert output["covered_mwh"] == covered and output["difference_mwh"] == difference
    assert output["exact_reconciliation"]["source_snapshot_verified"] is False
    assert output["missing_slots"] == ([1] if intervals[1] is None else [])


def test_unverified_or_missing_basis_blocks_exact_use():
    for snapshot in (None, "unknown", False):
        assert reconciliation_scope(snapshot=snapshot, coverage=True, row_identity=True, semantics=True) == {
            "basis": None, "missing": ["input_version"], "status": "unverified", "source_snapshot_verified": False}
    assert reconciliation_scope(snapshot=True, row_identity=False, coverage=True, semantics=True)["missing"] == ["row_identity"]
