"""Bounded evidence for a plant minimum at the start of a three-day window."""

from collections import Counter
from itertools import takewhile

from scripts.capstone_alignment_evidence import align
from scripts.capstone_bucket_evidence import ABSENT, MINUTE
from scripts.capstone_plant_daily import DAY, read_minutes, reason
from scripts.capstone_source_pairs import classify, number


def state(value):
    if value is ABSENT:
        return "missing_row"
    return "null" if value is None else "valid"


def continuation(prior, current):
    target = current[0]
    assert state(target) == "valid"
    assert target == min(v for v in current if state(v) == "valid")
    initial = sum(1 for _ in takewhile(lambda v: v == target, current))
    extra = 0
    boundary = "lookback_limit"
    for value in reversed(prior):
        if value != target:
            boundary = state(value)
            if boundary == "valid":
                boundary = "different"
            break
        extra += 1
    return dict(
        in_window_minutes=initial,
        preceding_equal_minutes=extra,
        observed_run_minutes=initial + extra,
        preceding_boundary=boundary,
    )


def paired(anchor, peer):
    counts = Counter()
    equal = 0
    for a, b in zip(anchor, peer, strict=True):
        counts[f"{state(a)}_{state(b)}"] += 1
        if state(a) == state(b) == "valid" and a == b:
            equal += 1
    return dict(counts, equal_valid_minutes=equal)


def compare_stretch(anchor, peer):
    """Classify exact decimal pairs only where both sources have valid readings."""
    coverage = paired(anchor, peer)
    counts = Counter(
        classify(a, b)
        for a, b in zip(anchor, peer, strict=True)
        if state(a) == state(b) == "valid"
    )
    assert counts.total() == coverage.get("valid_valid", 0)
    assert (
        counts["equal_zero"] + counts["equal_nonzero"]
        == coverage["equal_valid_minutes"]
    )
    return dict(
        minutes=len(anchor),
        coverage=coverage,
        comparisons=dict(
            equal_zero=counts["equal_zero"],
            equal_nonzero=counts["equal_nonzero"],
            anchor_zero_only=counts["first_zero_only"],
            peer_zero_only=counts["second_zero_only"],
            opposite_sign=counts["opposite_sign"],
            different_same_sign=counts["different_same_sign"],
        ),
    )


async def verify_pair_window(gateway, ref, keys, start, anchor, peer):
    result = compare_stretch(anchor, peer)
    common = 0
    for pos in range(0, len(anchor), 240):
        batch = [values[pos : pos + 240] for values in (anchor, peer)]
        left = start + pos * MINUTE
        common += await align(
            gateway,
            dict(
                start_time=left.isoformat(),
                end_time=(left + len(batch[0]) * MINUTE).isoformat(),
            ),
            [(ref, key) for key in keys],
            batch,
            [reason(window) for window in batch],
        )
    assert common == result["coverage"].get("valid_valid", 0)
    return dict(**result, aligned_common_minutes=common)


async def verify_lookback(gateway, ref, start, streams, previous, key, unit):
    """Keep the original target and compare the other source in the same minutes."""
    (peer,) = [k for k in streams if k != key]
    assert previous.keys() == streams.keys()
    result = continuation(previous[key], streams[key])
    left = result["in_window_minutes"]
    right = left
    while right < len(streams[key]) and streams[key][right] is ABSENT:
        right += 1
    assert left < right < len(streams[key])
    assert left >= 60 and right + 60 <= len(streams[key])
    target = streams[key][0]
    resumed = sum(1 for _ in takewhile(lambda v: v == target, streams[key][right:]))
    stop = min(len(streams[key]), right + max(60, resumed + 1))
    checked = {}
    for source in (key, peer):
        prior = previous[source]
        assert len(prior) == 1440
        prior_raw = await read_minutes(gateway, ref, source, start - DAY, prior, unit)
        raw = await read_minutes(
            gateway, ref, source, start, streams[source][:stop], unit
        )
        checked[source] = [
            number(v) if state(v) == "valid" else v for v in prior_raw + raw
        ]
        assert checked[source] == prior + streams[source][:stop]
    a, b = checked[key], checked[peer]
    assert continuation(a[:1440], a[1440:]) == result
    begin = 1440 - result["preceding_equal_minutes"]
    gap_start, gap_end = 1440 + left, 1440 + right
    end = gap_end + resumed
    assert all(v == target for v in a[begin:gap_start])
    assert all(v == target for v in a[gap_end:end])
    if end < len(a):
        assert a[end] != target

    async def verify(first, last):
        return await verify_pair_window(
            gateway,
            ref,
            (key, peer),
            start + (first - 1440) * MINUTE,
            a[first:last],
            b[first:last],
        )

    before = await verify(begin, gap_start)
    after = await verify(gap_end, end) if resumed else None
    pre_hour = compare_stretch(
        a[gap_start - 60 : gap_start], b[gap_start - 60 : gap_start]
    )
    post_hour = compare_stretch(a[gap_end : gap_end + 60], b[gap_end : gap_end + 60])
    return dict(
        **result,
        lookback_minutes=1440,
        prior_day=paired(a[:1440], b[:1440]),
        window_prefix=paired(a[1440:gap_start], b[1440:gap_start]),
        preceding_hour=pre_hour["coverage"],
        interruption=paired(a[gap_start:gap_end], b[gap_start:gap_end]),
        following_hour=post_hour["coverage"],
        pair_comparison=dict(
            before=before,
            after=after,
            preceding_hour=pre_hour["comparisons"],
            following_hour=post_hour["comparisons"],
        ),
    )
