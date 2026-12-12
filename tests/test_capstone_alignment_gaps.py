"""Do not infer valid evidence from empty common coverage alone."""

import pytest

from scripts.capstone_alignment_evidence import merge_indices


def segment(size, indices, status="ok", reason=None):
    return dict(
        status="ok" if status == "ok" else "partial",
        data=dict(
            common_coverage=dict(total_bins=size, complete_bin_indices=indices),
            series=[
                dict(
                    source_status=status,
                    gaps=[dict(reason=reason)] if reason else [],
                    bins=[dict(complete=i in indices) for i in range(size)],
                ),
                dict(source_status="ok", gaps=[], bins=[dict(complete=True)] * size),
            ],
        ),
    )


@pytest.mark.parametrize("reason", ["no_records", "no_valid_samples"])
def test_empty_segment_still_consumes_all_its_positions(reason):
    assert merge_indices(
        [
            segment(3, [0, 1, 2]),
            segment(5, [], "unavailable", reason),
            segment(4, [0, 1, 2, 3]),
        ]
    ) == [0, 1, 2, 8, 9, 10, 11]


@pytest.mark.parametrize(
    "status,reason",
    [
        ("error", "source_read_error"),
        ("error", "no_records"),
        ("unavailable", "missing_annual_partition"),
        ("unavailable", "source_not_connected"),
        ("unavailable", "result_limit_exceeded"),
        ("partial", "source_changed"),
        ("unavailable", None),
    ],
)
def test_failed_read_is_not_an_observed_gap(status, reason):
    with pytest.raises(ValueError):
        merge_indices([segment(5, [], status, reason)])


@pytest.mark.parametrize(
    "defect", ["receipt", "zero_size", "truncated", "unknown", "invented", "duplicate"]
)
def test_merge_rejects_unusable_body(defect):
    entry = segment(3, [0, 1, 2])
    data = entry["data"]
    if defect == "receipt":
        entry = dict(state="observed", observed_status="partial")
    elif defect == "zero_size":
        data["common_coverage"]["total_bins"] = 0
    elif defect == "truncated":
        data["series"][0]["bins"].pop()
    elif defect == "unknown":
        data["series"][0]["gaps"].append(dict(reason="unconfirmed"))
    elif defect == "invented":
        data["series"][0]["bins"][0]["complete"] = False
    else:
        data["common_coverage"]["complete_bin_indices"].append(2)
    with pytest.raises(ValueError):
        merge_indices([entry])


def test_no_response_cannot_be_treated_as_empty_coverage():
    with pytest.raises(ValueError):
        merge_indices([])


def test_unavailable_source_cannot_certify_a_complete_bin():
    with pytest.raises(ValueError):
        merge_indices([segment(2, [1], "unavailable", "no_records")])
