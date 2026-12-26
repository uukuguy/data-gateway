"""Offline comparison of one transmission section day with archived hourly rows."""

import argparse
from datetime import datetime
import json
from math import fsum, isfinite
from pathlib import Path
from zoneinfo import ZoneInfo


def compare(day, hours):
    start = (
        int(
            datetime.strptime(day["CREATE_DATE"], "%Y-%m-%d")
            .replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            .timestamp()
        )
        * 1000
    )
    samples = {}
    for row in hours:
        if any(row[k] != day[k] for k in ("ID", "DATASOURCE_ID", "MEAS_TYPE")):
            continue
        stamp = int(row["CREATE_TIME"])
        if not start <= stamp < start + 86400000:
            continue
        if (stamp - start) % 3600000 or stamp in samples:
            raise ValueError("Duplicate or misaligned source hour")
        for i in range(60):
            value = row[f"V{i:02d}"]
            if isinstance(value, bool) or not isfinite(float(value)):
                raise ValueError("Invalid minute")
            samples[stamp + i * 60000] = float(value)
    if len(samples) != 1440:
        raise ValueError(
            "Need exactly 1440 minutes of the same section, metric and source"
        )
    total = fsum(samples.values())
    computed = {
        "AVERAGE": total / 1440,
        "INTEGRAL_POWER": total / 60,
        "MAX_VALUE": max(samples.values()),
        "MIN_VALUE": min(samples.values()),
    }
    report = {}
    for key, value in computed.items():
        reported = float(day[key])
        item = dict(
            reported=reported, computed=value, matches=abs(value - reported) <= 0.00005
        )
        if key in ("MAX_VALUE", "MIN_VALUE"):
            t = int(day[key + "_TIME"])
            item.update(
                source_time_matches=samples.get(t) == value,
                computed_times=[
                    datetime.fromtimestamp(
                        ms / 1000, ZoneInfo("Asia/Shanghai")
                    ).isoformat()
                    for ms in sorted(samples)
                    if samples[ms] == value
                ],
            )
        report[key] = item
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("daily", type=Path)
    parser.add_argument("hourly", type=Path)
    args = parser.parse_args()
    (day,) = json.loads(args.daily.read_text())["rows"]
    if not day["ID"].startswith("0401") or day["MEAS_TYPE"] != "00002001":
        parser.error("Expected transmission section active power")
    print(
        json.dumps(compare(day, json.loads(args.hourly.read_text())["rows"]), indent=2)
    )
