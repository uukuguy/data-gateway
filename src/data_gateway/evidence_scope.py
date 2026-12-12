"""Separate source consistency and purpose eligibility from successful execution."""


def reconciliation_scope(*, snapshot=False, versioned_partition=False, retained_inputs=False,
                         row_identity=False, coverage=False, semantics=False):
    """Evidence flags are provided by adapters or trusted readers, never tool arguments."""
    basis = ("source_snapshot" if snapshot is True else "partition_version" if versioned_partition is True else
             "retained_inputs" if retained_inputs is True else None)
    checks = {"input_version": basis is not None, "row_identity": row_identity,
              "coverage": coverage, "semantics": semantics}
    missing = [key for key, value in checks.items() if value is not True]
    return {"status": "unverified" if missing else "verified", "basis": basis, "missing": missing,
            "source_snapshot_verified": snapshot is True}
