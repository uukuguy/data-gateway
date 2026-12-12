"""Compare a single plant metric across two sources without exporting readings."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import groupby

from scripts.capstone_alignment_evidence import align
from scripts.capstone_bucket_evidence import MINUTE
from scripts.capstone_region_evidence import execute
from scripts.capstone_year_boundary import MINUTE_FIELDS, check_raw_points


def number(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("non-numeric source reading") from None
    if not result.is_finite():
        raise ValueError("non-finite source reading")
    return result


def classify(a, b):
    if a is None and b is None:
        return "both_null"
    if a is None:
        return "first_null"
    if b is None:
        return "second_null"
    x, y = number(a), number(b)
    if x == y:
        return "equal_zero" if x == 0 else "equal_nonzero"
    if x == 0:
        return "first_zero_only"
    if y == 0:
        return "second_zero_only"
    if x.is_signed() != y.is_signed():
        return "opposite_sign"
    return "different_same_sign"


RUN_TYPES = ("first_zero_only", "second_zero_only", "opposite_sign")


class Runs:
    """Track one category by calendar minute, even across hourly row boundaries."""

    def __init__(self):
        self.last = None
        self.length = 0
        self.count = 0
        self.singletons = 0
        self.longest = 0
        self.ties = 0
        self.start = None
        self.minutes = 0

    def add(self, position):
        assert self.last is None or position > self.last
        self.minutes += 1
        if self.last is None or position != self.last + 1:
            self.count += 1
            self.singletons += 1
            self.length = 1
        else:
            self.length += 1
            if self.length == 2:
                self.singletons -= 1
        self.last = position
        if self.length > self.longest:
            self.start = position - self.length + 1
            self.longest = self.length
            self.ties = 1
        elif self.length == self.longest:
            self.ties += 1

    def summary(self):
        return dict(
            runs=self.count,
            single_minute_runs=self.singletons,
            longest_minutes=self.longest,
            longest_ties=self.ties,
        )


def read_window(db, table, site, code, key, start, size):
    """Read the one or two wide records touched by a bounded minute slice."""
    assert 0 < size <= 60
    left = start.replace(tzinfo=None)
    base = left.replace(minute=0)
    stop = left + size * MINUTE
    rows = db.execute(
        f"SELECT CREATE_TIME,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? AND DATASOURCE_ID=? AND CREATE_TIME>=? AND CREATE_TIME<? ORDER BY CREATE_TIME LIMIT 3",
        (site, code, key, str(base), str(stop)),
    )
    points = []
    for i, (stamp, *values) in enumerate(rows):
        expected = base + i * timedelta(hours=1)
        assert datetime.fromisoformat(stamp) == expected and expected < stop
        points.extend(values)
    result = points[left.minute : left.minute + size]
    assert len(result) == size and None not in result
    return result


async def verify_run(gateway, ref, keys, year, category, run, read):
    """Reclassify the first longest run and its in-year neighbors from raw decimals."""
    origin = datetime(year, 1, 1, tzinfo=timezone(timedelta(hours=8)))
    year_size = (origin.replace(year=year + 1) - origin) // MINUTE
    stop = run.start + run.longest
    left, right = max(0, run.start - 1), min(year_size, stop + 1)
    # These particular controls include two fully observed flanking minutes.
    # Fail on changed coverage instead of treating an unseen point as a zero.
    assert 0 <= left < right <= year_size and right - left <= 1440
    for begin in range(left, right, 60):
        end = min(right, begin + 60)
        start_time = origin + begin * MINUTE
        samples = []
        for key in keys:
            packet = await gateway(
                "query_object_series",
                metric_ref=ref,
                source_id=key,
                start_time=start_time.isoformat(),
                end_time=(origin + end * MINUTE).isoformat(),
                return_packet=True,
            )
            assert packet["provenance"]["source_id"] == key
            quality = packet["calculation"]
            assert (
                quality["expected_points"]
                == quality["received_points"]
                == quality["valid_points"]
                == end - begin
            )
            assert quality["off_grid_points"] == quality["duplicate_records"] == 0
            values = [point["source_value"] for point in packet["data"]["points"]]
            assert len(values) == end - begin
            check_raw_points(
                packet["data"],
                start_time,
                key,
                read(key, start_time, end - begin),
                "MW",
            )
            samples.append(values)
        for pos, (a, b) in enumerate(zip(*samples, strict=True), begin):
            assert (classify(a, b) == category) == (run.start <= pos < stop)
    return dict(
        verified_run_minutes=run.longest,
        verified_neighbor_minutes=right - left - run.longest,
    )


def compare_year(rows, year, keys):
    """Rows are ordered by local hour. Count each calendar position exactly once."""
    first, second = keys
    assert first != second
    counts = Counter()
    examples = {}
    runs = {kind: Runs() for kind in RUN_TYPES}
    origin = datetime(year, 1, 1)
    previous = None
    for stamp, group in groupby(rows, key=lambda row: datetime.fromisoformat(row[1])):
        assert (
            stamp.year == year
            and stamp.tzinfo is None
            and not (stamp.minute or stamp.second or stamp.microsecond)
        )
        assert previous is None or previous < stamp
        previous = stamp
        values = {}
        for key, _, *points in group:
            assert key in keys and key not in values and len(points) == 60
            values[key] = points
        if len(values) == 1:
            counts["one_row_missing"] += 60
            continue
        offset = (stamp - origin) // MINUTE
        for i, (a, b) in enumerate(zip(values[first], values[second], strict=True)):
            category = classify(a, b)
            if a is not None and b is not None and category not in examples:
                examples[category] = (stamp, i, (a, b))
            counts[category] += 1
            if category in runs:
                runs[category].add(offset + i)
    total = (datetime(year + 1, 1, 1) - datetime(year, 1, 1)) // MINUTE
    counts["both_rows_missing"] = total - sum(counts.values())
    assert counts["both_rows_missing"] >= 0
    different = {
        k: counts[k]
        for k in (
            "first_zero_only",
            "second_zero_only",
            "opposite_sign",
            "different_same_sign",
        )
    }
    return (
        dict(
            calendar_minutes=total,
            both_rows_missing=counts["both_rows_missing"],
            one_row_missing=counts["one_row_missing"],
            both_null=counts["both_null"],
            first_null=counts["first_null"],
            second_null=counts["second_null"],
            both_non_null=counts["equal_zero"]
            + counts["equal_nonzero"]
            + sum(different.values()),
            equal_zero=counts["equal_zero"],
            equal_nonzero=counts["equal_nonzero"],
            different=sum(different.values()),
            difference_counts=different,
        ),
        examples,
        runs,
    )


async def verify_pairs(call, gateway, db, table, entry, ref, keys, summaries):
    site = ref["object_ref"]["object_id"]
    code = ref["measurement_id"]
    rows = db.execute(
        f"SELECT DATASOURCE_ID,CREATE_TIME,{','.join(MINUTE_FIELDS)} FROM {table} WHERE ID=? AND MEAS_TYPE=? ORDER BY CREATE_TIME,DATASOURCE_ID",
        (site, code),
    )
    report, examples, runs = compare_year(rows, entry["year"], keys)
    # The two verified annual timelines in this fixture have the same stored hours.
    assert report["one_row_missing"] == 0
    for i, summary in enumerate(summaries):
        own, peer = (
            ("first_null", "second_null") if i == 0 else ("second_null", "first_null")
        )
        assert summary["null_minutes"] == report[own] + report["both_null"]
        assert summary["non_null_minutes"] == report["both_non_null"] + report[peer]
        assert (
            summary["records"] * 60 + report["both_rows_missing"]
            == report["calendar_minutes"]
        )
    assert examples
    for stamp, i, pair in examples.values():
        field = "t." + MINUTE_FIELDS[i]
        request = dict(
            table=entry["source_table"],
            columns=["t.DATASOURCE_ID", field],
            filters=[
                dict(field="t.ID", op="eq", value=site),
                dict(field="t.MEAS_TYPE", op="eq", value=code),
                dict(field="t.CREATE_TIME", op="eq", value=str(stamp)),
            ],
            limit=3,
        )
        actual = await execute(call, request, require_index=True)
        assert len(actual) == 2 and {
            r["t.DATASOURCE_ID"]: number(r[field]) for r in actual
        } == dict(zip(keys, map(number, pair), strict=True))
        start = stamp.replace(tzinfo=timezone(timedelta(hours=8))) + i * MINUTE
        bounds = dict(
            start_time=start.isoformat(), end_time=(start + MINUTE).isoformat()
        )
        for key, value in zip(keys, pair, strict=True):
            packet = await gateway(
                "query_object_series",
                metric_ref=ref,
                source_id=key,
                return_packet=True,
                **bounds,
            )
            assert packet["provenance"]["source_id"] == key
            check_raw_points(packet["data"], start, key, [value], "MW")
        assert (
            await align(
                gateway,
                bounds,
                [(ref, key) for key in keys],
                [[v] for v in pair],
                [None, None],
            )
            == 1
        )

    def read(key, start, size):
        return read_window(db, table, site, code, key, start, size)

    durations = {}
    for kind, run in runs.items():
        assert run.minutes == report["difference_counts"][kind]
        durations[kind] = run.summary()
        if run.count:
            durations[kind].update(
                await verify_run(gateway, ref, keys, entry["year"], kind, run, read)
            )
    return dict(
        **report,
        verified_example_categories=sorted(examples),
        difference_runs=durations,
    )
