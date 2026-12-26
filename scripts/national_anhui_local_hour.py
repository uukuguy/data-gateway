"""Capture source-specific observations for the four stations and cut lines."""

from datetime import date
import asyncio
import os
from .national_anhui_local import BASE, ST, ENDS
from .national_week_devices import records, capture
from .national_week_capture import AC, setup, save, SOURCE, SWITCHES, SLOTS
from .national_case_evidence import query


async def run():
    os.umask(0o077)
    async with setup() as s:

        async def fetch(name, table, cols, filters):
            path = BASE / (name + ".json")
            if path.exists():
                return
            try:
                doc = await query(s, table, cols, filters)
            except ValueError as exc:
                print("failed", table, exc)
                return
            if doc["source"] != SOURCE:
                raise ValueError("source")
            save(path, doc)
            print(name, len(doc["rows"]))

        ids = sorted({r["ID"] for r in records(BASE / ENDS)})
        if len(ids) != 186:
            raise ValueError("Incomplete terminals")
        for n in range(0, len(ids), 90):
            await capture(
                s, AC, ids[n : n + 90], date(2026, 12, 18), 12, 9000 + n // 90
            )
        for table in SWITCHES:
            await fetch(
                table,
                table,
                "ID ST_ID TIME DATASOURCE_ID STATUS_VALUE".split(),
                [
                    dict(field="ST_ID", op="in", value=ST),
                    dict(field="TIME", op="gte", value="2026-11-18 12:39:00"),
                    dict(field="TIME", op="lt", value="2026-12-18 12:39:00"),
                ],
            )
        for base in [
            "SG_DEV_BUSBAR",
            "SG_DEV_TRANSFMWD",
            "SG_DEV_SHUNTCAPACITOR",
            "SG_DEV_SHUNTREACTOR",
            "SG_CON_LOAD",
        ]:
            folder = BASE / (base + "_B")
            if not folder.exists():
                print("pending", base)
                continue
            ids = sorted({r["ID"] for r in records(folder)})
            if not ids:
                continue
            await fetch(
                base + "-hour",
                base + "_H1_MEA_2026",
                ["ID", "DATASOURCE_ID", "CREATE_TIME", "MEAS_TYPE", *SLOTS],
                [
                    dict(field="ID", op="in", value=ids),
                    dict(field="CREATE_TIME", op="eq", value="2026-12-18 12:00:00"),
                ],
            )


if __name__ == "__main__":
    asyncio.run(run())
