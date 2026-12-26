"""Check the historical window before starting large queries on previously empty tables."""

import asyncio
import os
from .national_week_capture import OUT, DAYS, SOURCE, period, setup, save


async def run():
    os.umask(0o077)
    filters = [period(DAYS[0], "CREATE_TIME")[0], period(DAYS[-1], "CREATE_TIME")[1]]
    async with setup() as s:
        for base in [
            "SG_CON_LOAD",
            "SG_DEV_BREAKER",
            "SG_DEV_DIS",
            "SG_DEV_PWRTRANSFM",
            "SG_DEV_CONVERGENCELINE",
            "SG_DEV_ALACLINE",
            "SG_DEV_TLINE",
        ]:
            table = base + "_H1_MEA_2026"
            result = (
                await s.call_tool(
                    "prepare_national_query",
                    dict(
                        table=table,
                        columns=["MEAS_TYPE"],
                        filters=filters,
                        group_by=["MEAS_TYPE"],
                        aggregates=[dict(function="count", column="*", alias="N_ROWS")],
                        inline_limit=200,
                        wait_seconds=30,
                        max_source_calls=5,
                    ),
                )
            ).structuredContent
            doc = result.get("data") or {}
            if doc.get("stored_rows") == 0 and doc.get("reported_count") == 0:
                doc.setdefault("rows", [])
            if (
                doc.get("state") != "succeeded"
                or doc["plan"]["source_fingerprint"] != SOURCE
                or doc["plan"]["filters"] != filters
                or doc["plan"]["table"] != table
                or "rows" not in doc
                or doc["reported_count"] != len(doc["rows"])
            ):
                print(table, "unconfirmed", doc.get("state"), flush=True)
                continue
            save(OUT / "availability" / (table + ".json"), doc)
            print(table, sum(int(r["N_ROWS"]) for r in doc["rows"]), flush=True)


if __name__ == "__main__":
    asyncio.run(run())
