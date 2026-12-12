"""Verify first extrema and tie counts on observed minutes, independently per source."""

from datetime import datetime

from scripts.capstone_bucket_evidence import ABSENT, MINUTE
from scripts.capstone_plant_columns import window_filters
from scripts.capstone_region_evidence import execute
from scripts.capstone_source_pairs import number
from scripts.capstone_year_boundary import MINUTE_FIELDS, check_raw_points


def merge_fields(rows, start, fields, streams):
    seen = set()
    for row in rows:
        key = row["t.DATASOURCE_ID"]
        stamp = datetime.fromisoformat(row["t.CREATE_TIME"])
        offset, remainder = divmod(stamp - start.replace(tzinfo=None), MINUTE)
        assert not remainder and offset % 60 == 0 and 0 <= offset < len(streams[key])
        assert (key, offset) not in seen
        seen.add((key, offset))
        for field in fields:
            pos = offset + int(field[1:])
            assert streams[key][pos] is ABSENT
            value = row["t." + field]
            streams[key][pos] = None if value is None else number(value)
    return seen


async def native_minutes(call, table, ref, start, samples):
    size = 3 * 1440
    streams = {k: [ABSENT] * size for k in samples}
    expected = {
        (key, i)
        for key, values in samples.items()
        for i in range(0, size, 60)
        if values[i] is not ABSENT
    }
    for fields in (MINUTE_FIELDS[:30], MINUTE_FIELDS[30:]):
        request = dict(
            table=table,
            columns=["t.DATASOURCE_ID", "t.CREATE_TIME", *("t." + f for f in fields)],
            filters=window_filters(ref, start, size),
            limit=145,
        )
        rows = await execute(call, request, require_index=True)
        assert merge_fields(rows, start, fields, streams) == expected
    for key, values in samples.items():
        for actual, raw in zip(streams[key], values, strict=True):
            if raw is ABSENT or raw is None:
                assert actual is raw
            else:
                assert actual == number(raw)
    return streams


def locate(values, start, summary):
    valid = [(i, v) for i, v in enumerate(values) if v is not ABSENT and v is not None]
    assert len(valid) == summary["count"] > 0
    offsets = set()
    counts = {}
    for name, op in (("min", min), ("max", max)):
        target = op(v for _, v in valid)
        positions = [i for i, v in valid if v == target]
        point = summary[name]
        assert point["value"] == float(target)
        assert datetime.fromisoformat(point["time"]) == start + positions[0] * MINUTE
        counts[name + "_occurrences"] = len(positions)
        offsets.update((positions[0], positions[-1]))
    return counts, sorted(offsets)


async def verify_extrema(gateway, ref, key, start, values, summary, unit):
    counts, offsets = locate(values, start, summary)
    for offset in offsets:
        left = start + offset * MINUTE
        packet = await gateway(
            "query_object_series",
            metric_ref=ref,
            source_id=key,
            start_time=left.isoformat(),
            end_time=(left + MINUTE).isoformat(),
            return_packet=True,
        )
        assert packet["provenance"]["source_id"] == key
        assert packet["calculation"]["valid_points"] == 1
        check_raw_points(packet["data"], left, key, [values[offset]], unit)
    return dict(
        **counts, raw_minutes_checked=len(offsets), first_timestamps_verified=True
    )
