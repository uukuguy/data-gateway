"""Two calendar months on one power binding, with optional target energy reconciliation."""

from datetime import datetime
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from math import gcd
import re

from .contracts import CHINA, parse_time, validate_window
from .series_analysis import _number, _text, calculate

MONTH_FORMULA = "gateway-months/1"


def month_window(month):
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("analysis_invalid_month")
    year, number = map(int, month.split("-"))
    if not 1 <= year < 9999:
        raise ValueError("analysis_invalid_month")
    return [
        datetime(year, number, 1, tzinfo=CHINA).isoformat(),
        datetime(year + (number == 12), number % 12 + 1, 1, tzinfo=CHINA).isoformat(),
    ]


def band_totals(pages, hours):
    # Called only on fully verified uniform interval means. Sum raw points once
    # to avoid rounding each day before averaging across the month.
    totals = [Decimal(0)] * (24 // hours)
    counts = [0] * len(totals)
    for page in pages:
        for timestamp, value in page["rows"]:
            index = parse_time(timestamp).hour // hours
            totals[index] += _number(value)
            counts[index] += 1
    return list(zip(totals, counts, strict=True))


def regroup(totals, stride):
    for i in range(0, len(totals), stride):
        part = totals[i : i + stride]
        count = sum(n for _, n in part)
        yield sum(total for total, _ in part) / count, count


def compare_bands(old, new, resolution, hours):
    stride = hours // resolution
    periods = []
    differences = []
    for i, ((a, na), (b, nb)) in enumerate(
        zip(regroup(old, stride), regroup(new, stride), strict=True)
    ):
        differences.append(b - a)
        periods.append(
            dict(
                start_hour=i * hours,
                end_hour=(i + 1) * hours,
                baseline_mean=_text(a),
                target_mean=_text(b),
                baseline_count=na,
                target_count=nb,
                difference=_text(b - a),
            )
        )
    best = max(differences)
    return dict(
        period_hours=hours,
        periods=periods,
        largest_increase=[
            row
            for row, delta in zip(periods, differences, strict=True)
            if delta == best and best > 0
        ],
    )


def calculate_months(plan, definitions, pages):
    if plan["formula"] != MONTH_FORMULA:
        raise ValueError("analysis_formula_unsupported")
    primary = definitions[0]
    cut = plan["baseline_shards"]
    before = pages[:cut]
    after = [[p for p in pages[cut:] if p["id"] == key] for key in plan["ids"]]
    baseline = plan["baseline_window"]
    target = [plan["start"], plan["end"]]
    hours = plan["period_hours"]

    def measure(series, window, inputs):
        start, end = validate_window(*window)
        return calculate(
            series,
            *window,
            "energy",
            int((end - start).total_seconds()),
            inputs,
            formula="gateway-series/2",
        )

    previous = measure([primary], baseline, [before])
    current = measure(definitions, target, after)
    left, right = previous["series"][0], current["series"][0]
    change = dict(
        unit=primary.unit,
        period_hours=hours,
        timezone="+08:00",
        order="target_minus_baseline",
        periods=[],
        largest_increase=[],
    )
    if all(row["quality"]["status"] == "verified" for row in [left, right]):
        with localcontext(Context(prec=96, rounding=ROUND_HALF_EVEN)):
            # Additional half- and quarter-day summaries are bounded and never
            # split an observation. Each retained input is visited just once.
            extra = [
                h for h in (12, 6) if h != hours and h * 3600 % primary.seconds == 0
            ]
            resolution = gcd(hours, *extra)
            old = band_totals(before, resolution)
            new = band_totals(after[0], resolution)
            change.update(compare_bands(old, new, resolution, hours))
            change["additional_periods"] = [
                compare_bands(old, new, resolution, h) for h in extra
            ]
    else:
        change["blockers"] = ["unverified_input"]
    return {
        **current,
        "formula": MONTH_FORMULA,
        "baseline": previous,
        "daily_period_change": change,
    }


def monthly_summary(data):
    """Expose complete quantities separately from point counts and partial contributions."""

    def row(month):
        power = month["series"][0]
        complete = power["quality"]["status"] == "verified"
        return dict(
            month=month["window"][0][:7],
            power_unit=power["unit"],
            peak=power["max"] if complete else None,
            mean=power["mean"] if complete else None,
            converted_energy_MWh=power["covered_total"] if complete else None,
        )

    target = row(data)
    if len(data["series"]) == 2:
        reported = data["series"][1]
        target["reported_energy_MWh"] = (
            reported["covered_total"]
            if reported["quality"]["status"] == "verified"
            else None
        )
        target["converted_minus_reported_MWh"] = data["comparison"]["difference"]
    profile = data["daily_period_change"]
    changes = [
        dict(
            from_hour=r["start_hour"],
            to_hour=r["end_hour"],
            mean_increase=r["difference"],
        )
        for band in [profile, *profile.get("additional_periods", [])]
        for r in band["periods"]
    ]
    return dict(
        baseline=row(data["baseline"]),
        target=target,
        power_change_unit=profile["unit"],
        target_minus_baseline_by_time=changes,
        timezone=profile["timezone"],
    )
