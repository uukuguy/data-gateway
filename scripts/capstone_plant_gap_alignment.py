"""Check a multi-day plant gap with independent cuts of the same minute axis."""

from itertools import pairwise

from scripts.capstone_alignment_evidence import check_bins, merge_indices
from scripts.capstone_bucket_evidence import ABSENT, MINUTE, check_series_revision
from scripts.capstone_plant_daily import reason

LIMIT = 240


def common_ranges(indices):
    """Compact zero-based minute positions into half-open intervals."""
    ranges = []
    for pos in indices:
        if ranges and pos == ranges[-1][1]:
            ranges[-1][1] += 1
        else:
            assert not ranges or pos > ranges[-1][1]
            ranges.append([pos, pos + 1])
    return ranges


async def verify_cuts(gateway, ref, start, keys, values, edges):
    queries = [dict(source_id=k, metric_ref=ref) for k in keys]
    assert edges[0] == 0 and all(len(v) == edges[-1] for v in values)
    packets = []
    for a, b in pairwise(edges):
        assert 0 < b - a <= LIMIT
        left = start + a * MINUTE
        windows = [v[a:b] for v in values]
        reasons = [reason(v) for v in windows]
        args = dict(
            queries=queries,
            bin_seconds=60,
            start_time=left.isoformat(),
            end_time=(start + b * MINUTE).isoformat(),
        )
        packet = await gateway(
            "align_object_metrics",
            **args,
            partial="alignment_incomplete" if any(reasons) else None,
            return_packet=True,
        )
        check_series_revision("align_object_metrics", args, packet)
        assert packet["status"] == ("partial" if any(reasons) else "ok")
        check_bins(packet["data"], queries, windows, reasons, size=b - a, start=left)
        packets.append(packet)
    indices = merge_indices(packets)
    bins = [
        [row for p in packets for row in p["data"]["series"][i]["bins"]]
        for i in range(len(keys))
    ]
    summary = dict(
        slices=len(packets),
        empty_common=sum(
            not p["data"]["common_coverage"]["complete_bin_indices"] for p in packets
        ),
        partial=sum(p["status"] == "partial" for p in packets),
    )
    return indices, bins, summary


async def verify_gap_alignment(gateway, ref, start, streams, key, left):
    (peer,) = [k for k in streams if k != key]
    keys = (key, peer)
    right = left
    while right < len(streams[key]) and streams[key][right] is ABSENT:
        right += 1
    assert 60 <= left < right and right + 60 <= len(streams[key])
    origin = start + (left - 60) * MINUTE
    values = [streams[k][left - 60 : right + 60] for k in keys]
    size = right - left + 120
    fixed = [*range(0, size, LIMIT), size]
    separated = [0, *range(60, size - 60, LIMIT), size - 60, size]
    expected = [
        i
        for i, pair in enumerate(zip(*values, strict=True))
        if all(v is not ABSENT and v is not None for v in pair)
    ]
    indices, bins, first = await verify_cuts(gateway, ref, origin, keys, values, fixed)
    other, rebuilt, second = await verify_cuts(
        gateway, ref, origin, keys, values, separated
    )
    assert indices == other == expected and bins == rebuilt
    sources = []
    for rows in bins:
        counts = {
            kind: sum(row[kind + "_points"] for row in rows)
            for kind in ("valid", "missing", "invalid")
        }
        assert sum(counts.values()) == size
        sources.append(counts)
    return dict(
        window_minutes=size,
        common_ranges=common_ranges(indices),
        common_minutes=len(indices),
        sources=sources,
        fixed=first,
        gap_edges=second,
    )
