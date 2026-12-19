"""Exact bounded MCP readbacks. Outputs declaration identifiers and counts only."""

import argparse
import asyncio
import json
import os
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from data_gateway.client import connect

HOUR = [f"V{i:02}" for i in range(60)]
DAY = [f"V{m // 60:02}{m % 60:02}" for m in range(15, 1441, 15)]
# object type, model, record family, foreign key, date, slots
ROUTES = [
    (
        "1210",
        "SG_DEV_ACLINEEND",
        "SG_DEV_ACLINE_H1_MEA",
        "ACLINEEND_ID",
        "CREATE_TIME",
        HOUR,
    ),
    (
        "1211",
        "SG_DEV_DCLINEEND",
        "SG_DEV_DCLINE_H1_MEA",
        "DCLINEEND_ID",
        "CREATE_TIME",
        HOUR,
    ),
    ("1213", "SG_DEV_ALACLINE", "SG_DEV_ALACLINE_H1_MEA", "ID", "CREATE_TIME", HOUR),
    ("1404", "SG_DEV_SVG", "SG_DEV_SVG_H1_MEA", "ID", "CREATE_TIME", HOUR),
    (
        "0403",
        "SG_CON_CONNECTIONLINE",
        "SG_CON_CONNECTIONLINE_F_SCHEDULE",
        "ID",
        "CREATE_DATE",
        DAY,
    ),
    (
        "0402",
        "SG_CON_CONTROLAREA",
        "SG_CON_CONTROLAREA_F_SYSLOAD_FORECAST",
        "ID",
        "DATA_DATE",
        ["V0000", *DAY],
    ),
    (
        "0457",
        "SG_CON_DCCONTROLAREA",
        "SG_CON_DCCONTROLAREA_F_SYSLOAD_FORECAST",
        "ID",
        "DATA_DATE",
        DAY,
    ),
]


def finite(v):
    try:
        return Decimal(str(v)).is_finite()
    except InvalidOperation:
        return False


async def read(session, table, columns, filters, size=2, sample=False):
    response = await session.call_tool(
        "prepare_national_query",
        dict(
            table=table,
            columns=columns,
            filters=[dict(field=k, op="eq", value=v) for k, v in filters.items()],
            page_size=size,
            inline_limit=size,
            wait_seconds=15,
            max_source_calls=1,
        ),
    )
    packet = response.structuredContent or {}
    data = packet.get("data") or {}
    if data.get("state") != "succeeded" and not (
        sample
        and data.get("state") == "budget_exhausted"
        and len(data.get("rows", [])) == size
    ):
        raise ValueError(str([g["reason"] for g in packet.get("gaps", [])]))
    if not sample and data.get("next_cursor"):
        raise ValueError("incomplete")
    if data.get("stored_rows") == 0:
        return []
    return [
        {k: codes.get(k) if codes.get(k) not in (None, "") else row[k] for k in columns}
        for row, codes in zip(data["rows"], data["source_codes"], strict=True)
    ]


async def check(session, route, mid, day):
    code, base, family, key, stamp, slots = route
    table = f"{family}_{day.year}"
    when = f"{day} {'12' if stamp == 'CREATE_TIME' else '00'}:00:00"
    fixed = {stamp: when, "MEAS_TYPE": mid}
    columns = [key, stamp, "MEAS_TYPE", "DATASOURCE_ID", *slots]
    if stamp == "DATA_DATE":
        columns.append("CREATE_DATE")
    if key != "ID":
        columns.extend(["ID", "ST_ID"])
    if code == "1213":
        columns.append("ALACLINEEND_ID")
    rows = await read(session, table, columns, fixed, 10, True)
    if not rows:
        return dict(state="empty")
    for row in rows:
        oid = row[key]
        if not (
            isinstance(oid, str)
            and oid.isdigit()
            and oid.startswith(code)
            and row["MEAS_TYPE"] == mid
            and row["DATASOURCE_ID"]
            and any(finite(row[k]) for k in slots)
        ):
            continue
        if stamp == "CREATE_TIME":
            from datetime import datetime

            expected = int(datetime.fromisoformat(when + "+08:00").timestamp() * 1000)
            if row[stamp] != expected:
                continue
        elif row[stamp] != str(day):
            continue
        endpoint = key != "ID"
        model = await read(
            session,
            base + "_B",
            ["ID", "LINE_ID", "ST_ID"] if endpoint else ["ID"],
            {"ID": oid},
        )
        if len(model) != 1 or model[0]["ID"] != oid:
            continue
        if endpoint:
            parent = model[0]["LINE_ID"]
            if (
                not parent
                or row["ID"] not in ("", None, parent)
                or row["ST_ID"] not in ("", None, model[0]["ST_ID"])
            ):
                continue
            if await read(
                session, base.removesuffix("END") + "_B", ["ID"], {"ID": parent}
            ) != [{"ID": parent}]:
                continue
        scope = {**fixed, key: oid, "DATASOURCE_ID": row["DATASOURCE_ID"]}
        if code == "1213":
            end_id = row["ALACLINEEND_ID"]
            if not isinstance(end_id, str) or not end_id.startswith("1214") or not end_id.isdigit():
                continue
            links = await read(session, "SG_DEV_ALACLINEEND_B", ["ID", "LINE_ID"], {"LINE_ID": oid})
            if links != [{"ID": end_id, "LINE_ID": oid}]:
                continue
            scope["ALACLINEEND_ID"] = end_id
        if stamp == "DATA_DATE":
            scope["CREATE_DATE"] = (
                date.fromisoformat(row["CREATE_DATE"]).isoformat() + " 00:00:00"
            )
        exact = await read(session, table, columns, scope)
        if exact != [row]:
            continue
        return dict(
            state="exact", numeric=sum(finite(row[k]) for k in slots), slots=len(slots)
        )
    return dict(state="unconfirmed")


async def check_daily_stat(session, mid, day):
    # No organization model or personnel fields. Only the declared daily fact.
    table = f"SG_ORG_DCC_H_RUNINDEX_{day.year}"
    values = ["MAX_VALUE", "MIN_VALUE", "INTEGRAL_POWER"]
    keys = ["ID", "DATA_DATE", "DATA_VERSION", "MEAS_TYPE"]
    cols = keys + values
    fixed = {"DATA_DATE": str(day) + " 00:00:00", "MEAS_TYPE": str(int(mid))}
    rows = await read(session, table, cols, fixed, 32, True)
    if not rows:
        return dict(state="empty")
    for row in sorted(rows, key=lambda r: -sum(finite(r[k]) for k in values)):
        if not (
            str(row["ID"]).startswith("0021")
            and row["MEAS_TYPE"] == fixed["MEAS_TYPE"]
            and row["DATA_DATE"] == str(day)
            and type(row["DATA_VERSION"]) is int
        ):
            continue
        filters = {**fixed, "DATA_VERSION": row["DATA_VERSION"], "ID": row["ID"]}
        if await read(session, table, cols, filters) == [row]:
            return dict(
                state="daily_fact_only",
                numeric=sum(finite(row[k]) for k in values),
                slots=len(values),
            )
    return dict(state="unconfirmed")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--daily-stat-only", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.connection.read_text())
    os.environ["DATA_GATEWAY_TOKEN"] = config["headers"]["Authorization"].split(" ", 1)[
        1
    ]
    async with connect(None, config["url"]) as session:
        for route in [("0021",)] if args.daily_stat_only else ROUTES:
            code = route[0]
            response = await session.call_tool(
                "search_national_directory",
                dict(kind="metrics", object_code=code, limit=200),
            )
            page = response.structuredContent["data"]
            if page.get("next_page"):
                raise ValueError("incomplete declarations")
            for row, raw in zip(page["rows"], page["codes"], strict=True):
                if (raw.get("OBJ_ID") or row["OBJ_ID"]) != code:
                    continue
                mid = raw.get("MEAS_ID") or row["MEAS_ID"]
                try:
                    result = (
                        await check_daily_stat(session, mid, args.day)
                        if args.daily_stat_only
                        else await check(session, route, mid, args.day)
                    )
                except ValueError as exc:
                    raise ValueError(f"Read failed for {code}/{mid}") from exc
                print(
                    json.dumps(dict(code=code, mid=mid, day=str(args.day), **result)),
                    flush=True,
                )


if __name__ == "__main__":
    asyncio.run(main())
