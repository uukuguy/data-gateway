"""The same complete-bin counts do not identify ordered alignment evidence."""

from copy import deepcopy

import pytest

from scripts.check_capstone_alignment_receipts import arguments, validate_plan


@pytest.mark.parametrize(
    "fault",
    [
        "reversed",
        "duplicate",
        "version",
        "other_metric",
        "gap",
        "overlap",
        "different_bin",
        "swapped_windows",
        "single",
        "reused_request",
        "no_request",
    ],
)
def test_reject_ambiguous_segment_evidence(fault):
    ref = dict(revision="v1", measurement_id="P")
    plan = [(deepcopy(arguments(ref, i)), str(i)) for i in range(2)]
    validate_plan(ref, plan)
    left, right = [row[0] for row in plan]
    queries = right["queries"]
    if fault == "reversed":
        queries.reverse()
    elif fault == "duplicate":
        queries[1] = queries[0]
    elif fault == "version":
        queries[0]["metric_ref"]["revision"] = "v2"
    elif fault == "other_metric":
        queries[1]["metric_ref"]["measurement_id"] = "Q"
    elif fault == "gap":
        right["start_time"] = right["end_time"]
    elif fault == "overlap":
        right["start_time"] = left["start_time"]
    elif fault == "different_bin":
        right["bin_seconds"] *= 2
    elif fault == "swapped_windows":
        plan.reverse()
    elif fault == "single":
        plan.pop()
    elif fault == "reused_request":
        plan[1] = (right, plan[0][1])
    else:
        plan[1] = (right, "")
    with pytest.raises(ValueError):
        validate_plan(ref, plan)


@pytest.mark.parametrize(
    "fault", [None, "index", "body", "order", "revision", "receipt"]
)
def test_full_window_uses_rebased_bin_positions_and_ordered_sources(fault):
    from scripts.check_capstone_alignment_receipts import (
        START,
        MINUTE,
        validate_segments,
        verify_whole,
    )

    ref = dict(revision="v1", measurement_id="P")
    segments = []
    for index in range(2):
        args = arguments(ref, index)
        series = [
            dict(
                **q,
                provenance=dict(source_revision="v1"),
                bins=[
                    dict(
                        start_time=(START + (index * 4 + n) * MINUTE).isoformat(),
                        end_time=(START + (index * 4 + n + 1) * MINUTE).isoformat(),
                        mean=n,
                    )
                    for n in range(4)
                ],
            )
            for q in args["queries"]
        ]
        segments.append(
            (
                args,
                dict(
                    status="partial",
                    provenance=dict(request_id=str(index)),
                    data=dict(
                        source_revision="v1",
                        series=series,
                        bin_seconds=60,
                        common_coverage=dict(
                            total_bins=4, complete_bin_indices=[0, 1, 2]
                        ),
                    ),
                ),
            )
        )
    whole = deepcopy(segments[0][1])
    data = whole["data"]
    data["common_coverage"].update(
        total_bins=8, complete_bin_indices=[0, 1, 2, 4, 5, 6]
    )
    for row, second in zip(
        data["series"], segments[1][1]["data"]["series"], strict=True
    ):
        row["bins"].extend(deepcopy(second["bins"]))
    if fault == "receipt":
        with pytest.raises(ValueError, match="body required"):
            validate_segments(ref, [(segments[0][0], dict(state="observed"))])
        return
    if fault == "index":
        data["common_coverage"]["complete_bin_indices"][-1] = 7
    elif fault == "body":
        data["series"][1]["bins"][-1]["mean"] = 9
    elif fault == "order":
        data["series"].reverse()
    elif fault == "revision":
        data["source_revision"] = "old"
    if fault:
        with pytest.raises(AssertionError):
            verify_whole(ref, segments, whole)
    else:
        verify_whole(ref, segments, whole)
