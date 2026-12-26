"""Read already computed daily features, never reconstruct missing days from telemetry."""

from datetime import date, datetime, timedelta, time
from zoneinfo import ZoneInfo
import re
from math import isfinite
from .planning import aware

ZONE = ZoneInfo("Asia/Shanghai")
GRID_GOALS = {
    "日峰谷负荷",
    "日最大负荷",
    "日最小负荷",
    "日平均负荷",
    "日负荷特征",
}
GRID = "SG_CON_PWRGRID"
LINE = "SG_DEV_ACLINE"
BUS = "SG_DEV_BUSBAR"
PROFILES = {
    **dict.fromkeys(GRID_GOALS, ("电网", GRID, "11032001")),
    "线路日有功特征": ("交流线路", LINE, "00002001"),
    "断面日有功特征": ("断面", "SG_CON_SECTION", "00002001"),
    "电厂日发电有功特征": ("电厂", "SG_CON_PLANT", "30022001"),
    "发电机日有功特征": ("发电机", "SG_DEV_GENERATOR", "00002001"),
    "变压器绕组日有功特征": ("变压器绕组", "SG_DEV_TRANSFMWD", "00002001"),
    "母线日电压特征": ("母线", BUS, "00002202"),
}
GOALS = set(PROFILES)
METRICS = {family: metric for _, family, metric in PROFILES.values()}
KEYS = ["ID", "DATASOURCE_ID", "MEAS_TYPE"]
VALUES = [
    "AVERAGE",
    "MAX_VALUE",
    "MAX_VALUE_TIME",
    "MIN_VALUE",
    "MIN_VALUE_TIME",
    "INTEGRAL_POWER",
]
PUBLISHED_GOALS = GRID_GOALS | {
    "电厂日发电有功特征",
    "断面日有功特征",
    "线路日有功特征",
}
ROUTE = dict(
    name="预计算日特征",
    entry="discover_national_bus",
    business_goals=sorted(PUBLISHED_GOALS),
    when="完整北京时间自然日，调度口径电网负荷、线路分端/输电断面有功或电厂发电有功。指定 object_name、preferred_data_source_id 和起止时刻。单次传一个 business_goal。",
    steps=["discover_national_bus", "prepare_national_query", "read_national_result"],
    limits="月、年调度负荷峰谷按同源完整日表分段归并，缺日只报告已覆盖范围。非电网对象仅返回源报极值，不推断有符号极值。断面指输电断面。缺日、重复或数据源不明时报告缺口，不自动改查分钟量测。非整日、持续时长和爬坡不适用。",
)


def periods(start, end):
    a, b = (aware(x).astimezone(ZONE) for x in (start, end))
    if (
        a.time() != time.min
        or b.time() != time.min
        or b.date() > datetime.now(ZONE).date()
        or not 1 <= (b - a).days <= 366
    ):
        raise ValueError(
            "日特征仅支持已结束的北京时间完整自然日，含起点不含终点，最多366天"
        )
    day = a.date()
    while day < b.date():
        stop = min(b.date(), date(day.year + 1, 1, 1), day + timedelta(days=90))
        yield day, stop
        day = stop


def request(family, keys, start, end):
    filters = [dict(field=k, op="eq", value=v) for k, v in keys.items()]
    if (end - start).days == 1:
        filters.append(dict(field="CREATE_DATE", op="eq", value=start.isoformat()))
    else:
        filters.extend(
            dict(field="CREATE_DATE", op=op, value=d.isoformat())
            for op, d in [("gte", start), ("lt", end)]
        )
    return dict(
        table=f"{family}_H_STA_POW_{start.year}",
        columns=[*keys, "CREATE_DATE", *VALUES],
        filters=filters,
        page_size=100,
        max_source_calls=1,
        wait_seconds=10,
        sync_max_pages=1,
        inline_limit=100,
    )


def discover(bus, goal, kind, name, start, end, scope, source):
    from .data_atlas import resolve_object_locally

    from .directory_projection import CORE_TABLES, object_code

    expected_kind, family, metric = PROFILES[goal]
    line = family == LINE
    if kind != expected_kind or scope not in (
        (None, "调度口径") if family == GRID else (None,)
    ):
        raise ValueError("日特征对象或口径不匹配")
    missing = [
        k
        for k, v in (
            ("object_name", name),
            ("start_time", start),
            ("end_time", end),
            ("preferred_data_source_id", source),
        )
        if not v
    ]
    out = dict(
        business_goal=goal,
        object_type=kind,
        missing_inputs=missing,
        next_actions=[],
        state="needs_input",
        feature_scope="source_precomputed_daily",
        automatic_minute_fallback=False,
    )
    if family == GRID and not scope:
        missing.append("business_scope")
        out["state"] = "needs_business_scope"
    if missing:
        return out
    if not re.fullmatch("[0-9]{10}", source):
        raise ValueError("需提供明确的原始数据源编码")
    windows = list(periods(start, end))
    base = family + "_B"
    if not line and name.isascii() and name.isdigit():
        if object_code(name) != CORE_TABLES[base]["object_type"]:
            raise ValueError("国调对象编码与日特征类型不匹配")
        choices = {"candidates": [{"source_codes": {"ID": name}}]}
        out["identity_source"] = "caller_code_format_checked"
    else:
        catalog = bus.directory_catalog()
        choices = resolve_object_locally(catalog, base, name) if catalog else {}
        out["identity_source"] = "atlas"
    candidates = choices.get("candidates", [])
    if len(candidates) != 1:
        out.update(
            state="needs_object_identity",
            candidate_count=len(candidates),
            choice_points=choices.get("choice_points", []),
        )
        missing.append("unique_atlas_object")
        return out
    obj = candidates[0]["source_codes"]
    stations = [obj.get("START_ST_ID"), obj.get("END_ST_ID")] if line else [None]
    if line and (not all(stations) or stations[0] == stations[1]):
        missing.append("distinct_station_ids")
        return out
    out.update(
        state="ready_for_daily_features",
        object_id=obj["ID"],
        metric_id=metric,
        data_source_id=source,
        requested_window_verified=False,
    )
    for station in stations:
        keys = dict(ID=obj["ID"], DATASOURCE_ID=source, MEAS_TYPE=metric)
        if line:
            keys["ST_ID"] = station
        for a, b in windows:
            out["next_actions"].append(
                dict(
                    tool="prepare_national_query",
                    arguments=request(family, keys, a, b),
                    purpose="读取源端日特征，按日期、来源和厂站端独立核验",
                    applicable_when="授权范围内无相同已存结果，逐项串行执行，失败即停",
                )
            )
    return out


def describe(plan):
    from .directory_projection import CORE_TABLES, object_code

    if plan.get("aggregate"):
        return None
    m = re.fullmatch(r"(SG_[A-Z_]+)_H_STA_POW_(20[0-9]{2})", plan.get("table", ""))
    if not m or m[1] not in METRICS:
        return None
    filters = plan["filters"]
    fields = KEYS + (["ST_ID"] if m[1] == LINE else [])
    keys = {
        f["field"]: f["value"]
        for f in filters
        if f["op"] == "eq" and f["field"] in fields
    }
    dates = {f["op"]: f["value"] for f in filters if f["field"] == "CREATE_DATE"}
    if (
        object_code(keys.get("ID")) != CORE_TABLES[m[1] + "_B"]["object_type"]
        or object_code(keys.get("DATASOURCE_ID")) != "0021"
        or (
            m[1] == LINE
            and object_code(keys.get("ST_ID")) not in {"0111", "0112", "0113"}
        )
        or keys.get("MEAS_TYPE") != METRICS[m[1]]
        or set(keys) != set(fields)
        or len(filters) != len(keys) + len(dates)
        or not set(fields + ["CREATE_DATE"] + VALUES) <= set(plan["columns"])
    ):
        return None
    try:
        if set(dates) == {"eq"}:
            a = date.fromisoformat(dates["eq"])
            b = a + timedelta(days=1)
        elif set(dates) == {"gte", "lt"}:
            a, b = date.fromisoformat(dates["gte"]), date.fromisoformat(dates["lt"])
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if (
        not 1 <= (b - a).days <= 366
        or a.year != int(m[2])
        or (b - timedelta(days=1)).year != a.year
    ):
        return None
    return dict(
        origin="source_precomputed_daily",
        table=plan["table"],
        scope="one_object_source_endpoint_and_partition",
        object_type=next(
            kind for kind, family, _ in PROFILES.values() if family == m[1]
        ),
        schema_version=2,
        extrema_semantics="source_reported_only",
        minute_coverage_verified=False,
        timezone="Asia/Shanghai",
        keys=keys,
        start=a.isoformat(),
        end_exclusive=b.isoformat(),
        expected_days=(b - a).days,
        automatic_minute_fallback=False,
    )


def claim_policy(complete, exact_days, valid_rows, dispatch, single, voltage):
    covered = complete and exact_days and valid_rows
    return covered, covered and dispatch, covered and single and not voltage


def candidate_allowed(supported, consistent, value_ok, time_ok):
    return supported and consistent and value_ok and time_ok


def checked_value(value, field, day):
    if isinstance(value, bool) or not isfinite(float(value)):
        raise ValueError
    number = float(value)
    if field.endswith("_TIME"):
        if (
            not number.is_integer()
            or datetime.fromtimestamp(number / 1000, ZONE).date().isoformat() != day
        ):
            raise ValueError
        return int(number)
    return number


def audit(spec, values, complete):
    result = dict(spec, coverage="incomplete_result", business_quality_verified=False)
    if not complete:
        return result
    a = date.fromisoformat(spec["start"])
    expected = {
        (a + timedelta(days=i)).isoformat() for i in range(spec["expected_days"])
    }
    voltage = spec["table"].startswith(BUS + "_")
    dispatch = spec["table"].startswith(GRID + "_")
    required = [k for k in VALUES if not voltage or k != "INTEGRAL_POWER"]
    rows = {}
    duplicates = set()
    errors = set()
    for x in values:
        row = dict(x["row"])
        row.update({k: v for k, v in x["codes"].items() if v not in (None, "")})
        d = row.get("CREATE_DATE")
        if (
            not isinstance(d, str)
            or d not in expected
            or any(row.get(k) != v for k, v in spec["keys"].items())
        ):
            errors.add("identity_or_date_mismatch")
            continue
        if d in rows:
            errors.add("duplicate_day")
            duplicates.add(d)
        rows[d] = row

    section = spec["table"].startswith("SG_CON_SECTION_")
    valid = []
    days = []
    candidates = []
    counts = dict.fromkeys(required, 0)
    for d in sorted(rows.keys() - duplicates):
        row = rows[d]
        fields = {}
        for k in required:
            try:
                fields[k] = checked_value(row[k], k, d)
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                errors.add("invalid_feature_or_timestamp")
        day = dict(date=d, invalid_fields=sorted(set(required) - fields.keys()))
        if "ST_ID" in spec["keys"]:
            day["end_label"] = spec["keys"]["ST_ID"]
        if "AVERAGE" in fields:
            day["average"] = fields["AVERAGE"]
        if "INTEGRAL_POWER" in fields:
            day["integral_power"] = fields["INTEGRAL_POWER"]
        conflict = dispatch and any(
            left in fields and right in fields and fields[left] > fields[right]
            for left, right in (
                ("MIN_VALUE", "AVERAGE"),
                ("AVERAGE", "MAX_VALUE"),
                ("MIN_VALUE", "MAX_VALUE"),
            )
        )
        if conflict:
            errors.add("inconsistent_dispatch_range")
            day["range_conflict"] = True
        for k in fields:
            counts[k] += 1
        extrema = {}
        for label, key in (("maximum", "MAX_VALUE"), ("minimum", "MIN_VALUE")):
            time_key = key + "_TIME"
            if key in fields:
                extrema[key.lower()] = fields[key]
            if not candidate_allowed(
                dispatch or section, not conflict, key in fields, time_key in fields
            ):
                continue
            ms = fields[time_key]
            if section:
                extrema[time_key.lower()] = ms
            candidates.append(
                dict(
                    date=d,
                    scope="transmission_section_active_power"
                    if section
                    else "dispatch_load",
                    extremum=label,
                    value=fields[key],
                    time_ms=ms,
                    history_at=datetime.fromtimestamp(ms / 1000, ZONE).isoformat(),
                    semantics="source_reported_only" if section else "dispatch_load",
                    case_match_verified=False,
                )
            )
        if extrema:
            day["source_extrema"] = extrema
        days.append(day)
        if not day["invalid_fields"] and not conflict:
            valid.append(row)
    result.update(
        missing_days=sorted(expected - rows.keys()),
        duplicate_days=sorted(duplicates),
        issues=sorted(errors),
        valid_days=len(valid),
        coverage="incomplete",
        field_valid_days=counts,
        case_candidates=candidates,
    )
    if days:
        result["days"] = days
    if section:
        result["warnings"] = [
            "输电断面候选仅代表源报有功极值时刻，不能推断省网负荷峰谷、最大反向潮流或过载。"
        ]
    covered, top_level, integral = claim_policy(
        complete,
        rows.keys() == expected,
        not errors,
        dispatch,
        len(valid) == 1,
        voltage,
    )
    if covered:
        ordered = valid
        result["coverage"] = "complete"
        if len(valid) == 1:
            result["average"] = float(valid[0]["AVERAGE"])
            if integral:
                result["integral_power"] = float(valid[0]["INTEGRAL_POWER"])
        if not top_level:
            result["source_extrema"] = [
                {
                    k: row[k]
                    for k in (
                        "CREATE_DATE",
                        "MAX_VALUE",
                        "MAX_VALUE_TIME",
                        "MIN_VALUE",
                        "MIN_VALUE_TIME",
                    )
                }
                for row in sorted(valid, key=lambda r: r["CREATE_DATE"])
            ]
            return result
        result.update(
            extrema_semantics="verified_top_level",
            maximum=max(float(r["MAX_VALUE"]) for r in valid),
            minimum=min(float(r["MIN_VALUE"]) for r in valid),
        )
        for key, field in (("maximum", "MAX_VALUE"), ("minimum", "MIN_VALUE")):
            result[key + "_times"] = [
                int(float(r[field + "_TIME"]))
                for r in ordered
                if float(r[field]) == result[key]
            ]
            result[key + "_times_iso"] = [
                datetime.fromtimestamp(ms / 1000, ZONE).isoformat()
                for ms in result[key + "_times"]
            ]
    return result
