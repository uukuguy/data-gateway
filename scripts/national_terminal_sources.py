"""Bound historical P/Q reads to the complete reporting-source inventory for one hour."""

import json
from datetime import datetime, timezone

from .national_case_evidence import ROOT

PQ = ["00002001", "00002002"]


def window(point):
    dt = datetime.fromisoformat(point["time"])
    if (
        dt.utcoffset() is None
        or dt.utcoffset().total_seconds() != 28800
        or dt.strftime("V%M") != point["slot"]
        or dt.second
        or dt.microsecond
    ):
        raise ValueError("Invalid terminal time")
    return "SG_DEV_ACLINE_H1_MEA_" + str(dt.year), [
        dict(field="CREATE_TIME", op="eq", value=dt.strftime("%Y-%m-%d %H:00:00")),
        dict(field="MEAS_TYPE", op="in", value=PQ),
    ]


def inventory_path(point):
    return ROOT / (
        "line-sources-"
        + datetime.fromisoformat(point["time"]).strftime("%Y%m%d-%H")
        + ".json"
    )


def validate(data, point):
    table, filters = window(point)
    rows = data["rows"]
    plan = data["plan"]
    if (
        data["state"] != "succeeded"
        or not data.get("job_id")
        or plan["source_fingerprint"] != point["source"]
        or plan["table"] != table
        or plan["filters"] != filters
        or plan["group_by"] != ["DATASOURCE_ID"]
        or plan["request"]["aggregates"]
        != [dict(function="count", column="*", alias="N_ROWS")]
        or not 0 < len(rows) <= 100
        or len(rows) != data["stored_rows"]
        or len(rows) != data["reported_count"]
    ):
        raise ValueError("Incomplete terminal source inventory")
    if any(
        not str(r["N_ROWS"]).isascii() or not str(r["N_ROWS"]).isdigit() for r in rows
    ):
        raise ValueError("Invalid terminal row count")
    counts = {r["DATASOURCE_ID"]: int(r["N_ROWS"]) for r in rows}
    if len(counts) != len(rows) or any(
        not isinstance(key, str) or not key.isdigit() or total <= 0
        for key, total in counts.items()
    ):
        raise ValueError("Ambiguous terminal sources")
    return counts


async def discover(session, point):
    table, filters = window(point)
    packet = (
        await session.call_tool(
            "prepare_national_query",
            dict(
                table=table,
                columns=["DATASOURCE_ID"],
                filters=filters,
                group_by=["DATASOURCE_ID"],
                aggregates=[dict(function="count", column="*", alias="N_ROWS")],
                inline_limit=200,
                wait_seconds=30,
                max_source_calls=5,
            ),
        )
    ).structuredContent
    data = packet["data"]
    counts = validate(data, point)
    path = inventory_path(point)
    if path.exists() and validate(json.loads(path.read_text()), point) != counts:
        raise ValueError(
            "Reporting-source inventory changed. Reconcile before publishing."
        )
    data["retrieved"] = datetime.now(timezone.utc).isoformat()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, allow_nan=False))
    tmp.replace(path)
    return dict(field="DATASOURCE_ID", op="in", value=sorted(counts))


def provenance(point):
    """Identify the inventory without publishing other grids' source identifiers."""
    import hashlib

    path = inventory_path(point)
    if not path.exists():
        return None
    raw = path.read_bytes()
    data = json.loads(raw)
    counts = validate(data, point)
    return dict(
        table=data["plan"]["table"],
        job_id=data["job_id"],
        retrieved=data["retrieved"],
        sha256=hashlib.sha256(raw).hexdigest(),
        sources=len(counts),
        rows=sum(counts.values()),
    )


def coverage(lines, observed, pairs, slot):
    """Classify each terminal once, retaining duplicate and missing evidence."""
    from collections import Counter, defaultdict
    from math import isfinite

    def finite(value):
        try:
            return not isinstance(value, bool) and isfinite(float(value))
        except (ValueError, TypeError, OverflowError):
            return False

    def classify(key):
        if key not in observed:
            return "not_queried"
        groups = defaultdict(lambda: defaultdict(list))
        for row in observed[key]["rows"]:
            if row["MEAS_TYPE"] in PQ and row["DATASOURCE_ID"]:
                groups[row["DATASOURCE_ID"]][row["MEAS_TYPE"]].append(row[slot])
        if not groups:
            return "no_pq_rows_with_source"
        if any(
            all(len(g[m]) == 1 and finite(g[m][0]) for m in PQ) for g in groups.values()
        ):
            return "unique_pq_within_source"
        if any(len(values) > 1 for g in groups.values() for values in g.values()):
            return "duplicate_without_valid_pair"
        return "missing_or_nonfinite_pq"

    statuses = Counter()
    types = Counter()
    by_source = Counter(p["source"] for p in pairs)
    paired = Counter(p["line_id"] for p in pairs)
    typed_pairs = 0
    for line in lines:
        typed = len(line["terminals"]) == 2 and "node_unverified" not in line["gaps"]
        for terminal in line["terminals"]:
            statuses[classify(str(terminal["end"]["ID"]))] += 1
            nodes = terminal["nodes"]
            kind = (
                (str(nodes[0].get("TYPE") or "").strip() or "unknown")
                if len(nodes) == 1
                else "unresolved"
            )
            types[kind] += 1
            typed = typed and kind in ("连接点", "母线")
        if typed and line["atlas"]["id"] in paired:
            typed_pairs += 1
    return dict(
        terminal_status=dict(statuses),
        node_types=dict(types),
        paired_lines_by_source=dict(by_source),
        counts=dict(
            terminals_with_same_source_pq=statuses["unique_pq_within_source"],
            paired_lines_multiple_sources=sum(n > 1 for n in paired.values()),
            paired_lines_connection_or_bus=typed_pairs,
            max_paired_lines_one_source=max(by_source.values(), default=0),
        ),
    )
