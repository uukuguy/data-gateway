"""Bounded evidence for a plant minimum at the start of a three-day window."""

from collections import Counter
from itertools import takewhile

from scripts.capstone_bucket_evidence import ABSENT
from scripts.capstone_plant_daily import DAY, read_minutes
from scripts.capstone_source_pairs import number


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
    stop = right + 60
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
    return dict(
        **result,
        lookback_minutes=1440,
        prior_day=paired(a[:1440], b[:1440]),
        window_prefix=paired(a[1440 : 1440 + left], b[1440 : 1440 + left]),
        preceding_hour=paired(
            a[1440 + left - 60 : 1440 + left], b[1440 + left - 60 : 1440 + left]
        ),
        interruption=paired(
            a[1440 + left : 1440 + right], b[1440 + left : 1440 + right]
        ),
        following_hour=paired(a[1440 + right :], b[1440 + right :]),
    )
