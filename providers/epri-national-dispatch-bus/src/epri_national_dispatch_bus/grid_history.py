"""Grid context for historical studies. Never turn aggregate observations into bus injections."""

from datetime import date, datetime, time, timedelta
import json
from math import fsum, isfinite
import zipfile

from .history_records import CHINA, KEYS, SLOTS, original_rows
from .operations import literal
from .source import query_sql

INDICATORS = ("11032001", "51032001", "13052001")
SOURCE = "0021990100"


def window(when, max_age, now):
    if not 0 <= max_age <= 1440:
        raise ValueError("Invalid lookback")
    if len(when) == 10:
        day = date.fromisoformat(when)
        if max_age or day >= now.astimezone(CHINA).date():
            raise ValueError("请选择已结束的北京时间自然日，日统计不允许回填。")
        start = datetime.combine(day, time.min, CHINA)
        return "day", start, start + timedelta(days=1)
    target = datetime.fromisoformat(when)
    if target.tzinfo is None or target.second or target.microsecond or target >= now:
        raise ValueError("请指定带时区、已过去的整分钟时间。")
    target = target.astimezone(CHINA)
    return "as_of", target - timedelta(minutes=max_age), target + timedelta(minutes=1)


def summarize(grid, rows, mode, start, end):
    points = {m: [] for m in INDICATORS}
    seen = set()
    for row in rows:
        stamp = datetime.fromtimestamp(int(row["CREATE_TIME"]) / 1000, CHINA)
        metric = row["MEAS_TYPE"]
        if (
            str(row["ID"]) != grid
            or row["DATASOURCE_ID"] != SOURCE
            or metric not in points
            or stamp.minute
            or stamp.second
            or stamp.microsecond
            or (stamp, metric) in seen
        ):
            raise ValueError("Mismatched or duplicate hourly series")
        seen.add((stamp, metric))
        for i, slot in enumerate(SLOTS):
            t = stamp + timedelta(minutes=i)
            if not start <= t < end:
                continue
            raw = row.get(slot)
            try:
                if not isinstance(raw, bool) and isfinite(float(raw)):
                    points[metric].append((t, float(raw)))
            except (ValueError, TypeError):
                continue
    results = {}
    for metric, series in points.items():
        series.sort()
        if mode == "day":
            result = dict(observed_minutes=len(series), missing_minutes=1440 - len(series))
            if series:
                peak, low = max(series, key=lambda x: x[1]), min(series, key=lambda x: x[1])
                result.update(
                    minimum=low[1],
                    minimum_time=low[0].isoformat(),
                    maximum=peak[1],
                    maximum_time=peak[0].isoformat(),
                    observed_mean=fsum(v for _, v in series) / len(series),
                )
        elif series:
            t, value = series[-1]
            result = dict(
                observed_at=t.isoformat(), value=value, age_minutes=int((end - t).total_seconds() / 60) - 1
            )
        else:
            result = dict(value=None, observed_at=None, age_minutes=None)
        results[metric] = result
    return dict(
        mode=mode,
        start=start.isoformat(),
        end_exclusive=end.isoformat(),
        data_source_id=SOURCE,
        metrics=results,
        business_quality="unknown",
        historical_topology_verified=False,
        scope="电网汇总量，日均值只统计有效分钟。未插值，不能用作节点注入。",
    )


def historical_context(bus, grid, when, max_age, archive_path=None):
    mode, start, end = window(when, max_age, datetime.now(CHINA))
    day = start.date()
    rows, captures, missing = [], [], []
    changes = previous = None
    while day <= (end - timedelta(minutes=1)).date():
        if hasattr(bus, "archive"):
            name = f"history/{day}.json"
            if archive_path is None:
                missing.append(str(day))
            else:
                with zipfile.ZipFile(archive_path) as archive:
                    event_path = f"switches/{day}.json"
                    if day == (end - timedelta(minutes=1)).date() and event_path in archive.namelist():
                        changes = json.loads(archive.read(event_path))
                        prior_path = f"switches/{day - timedelta(days=1)}.json"
                        if prior_path in archive.namelist():
                            previous = json.loads(archive.read(prior_path))
                    if name not in archive.namelist():
                        missing.append(str(day))
                    else:
                        doc = json.loads(archive.read(name))
                        rows.extend(doc.pop("rows"))
                        captures.append(doc)
        else:
            table = f"SG_CON_PWRGRID_H1_MEA_{day.year}"
            columns = KEYS + SLOTS
            sql = (
                f"SELECT {','.join(columns)} FROM SG_DB:{table} WHERE ID={literal(grid)} "
                f"AND DATASOURCE_ID={literal(SOURCE)} AND MEAS_TYPE IN ({','.join(map(literal, INDICATORS))}) "
                f"AND CREATE_TIME>={literal(str(day) + ' 00:00:00')} "
                f"AND CREATE_TIME<{literal(str(day + timedelta(days=1)) + ' 00:00:00')} ORDER BY CREATE_TIME,MEAS_TYPE"
            )
            page = query_sql(
                bus.call,
                table,
                columns,
                sql,
                page_index=1,
                page_size=200,
                timeout_seconds=20,
                query_class="history_detail",
            )
            if page["next_page"] is not None:
                raise ValueError("Unexpected history pagination")
            rows.extend(original_rows(page))
            captures.append(dict(table=table, retrieved=datetime.now(CHINA).isoformat(), source=bus.fingerprint))
        day += timedelta(days=1)
    result = summarize(grid, rows, mode, start, end)
    result.update(requested=when, max_age_minutes=max_age, captures=captures, uncaptured_days=missing)
    if changes is not None:
        from .operating_inputs import switch_history

        cutoff = end - (timedelta(milliseconds=1) if mode == "day" else timedelta(minutes=1))
        streams = switch_history(changes, cutoff)
        prior = switch_history(previous or [], cutoff)
        known = {
            (r["device"], r["source"]) for r in prior if not r["ambiguous"] and r["last_code"] not in ("", None)
        }
        result["switch_events"] = dict(
            previous_day_available=previous is not None,
            previous_day_unambiguous_pairs=len(known),
            changed_pairs_with_prior_event=sum((r["device"], r["source"]) in known for r in streams),
            cutoff=cutoff.isoformat(),
            changes=sum(r["changes"] for r in streams),
            device_source_pairs=len(streams),
            ambiguous_latest=sum(r["ambiguous"] for r in streams),
            initial_state_verified=False,
            scope="仅统计目标日截至指定时间的厂站变位，不能推断未变位设备状态。",
        )
    if missing:
        result["metrics"] = {}
    return result
