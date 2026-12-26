"""Obtain device identity and lifecycle fields for the matched Anhui sample."""

import asyncio
import json
import os
from .national_case_evidence import batches, setup
from .national_week_capture import OUT, AC, ROOT
from .national_week_devices import records

DIR = OUT / "anhui-registry"


async def run():
    os.umask(0o077)
    DIR.mkdir(exist_ok=True)
    jobs = json.loads((OUT / "anhui-peak.json").read_text())["jobs"]
    async with setup() as s:
        for base, extra in [
            ("SG_DEV_GENERATOR", "RUNNING_STATE OPERATE_DATE RATED_POWER POWER_TYPE"),
            ("SG_DEV_BUSBAR", "RUNNING_STATE OPERATE_DATE VOLTAGE_TYPE"),
            (AC, "LINE_ID"),
            ("SG_DEV_TRANSFMWD", "TRANSFM_ID WIND_TYPE VOLTAGE_TYPE"),
        ]:
            table = base + ("END_B" if base == AC else "_B")
            ids = [k for b, keys, _ in jobs if b == base for k in keys]
            rows = await batches(
                s,
                table,
                "ID",
                ids,
                size=400,
                columns=("ID ST_ID NAME DEV_ID ON_TIME OFF_TIME " + extra).split(),
                root=DIR,
            )
            print(table, len(ids), len(rows))

        parents = OUT / "anhui-parents"
        parents.mkdir(exist_ok=True)
        for child, field, table in [
            ("SG_DEV_TRANSFMWD_B", "TRANSFM_ID", "SG_DEV_PWRTRANSFM_B"),
            ("SG_DEV_ACLINEEND_B", "LINE_ID", "SG_DEV_ACLINE_B"),
        ]:
            ids = {r[field] for r in records(DIR / child) if r[field]} - {
                r["ID"] for r in records(ROOT / table)
            }
            rows = await batches(
                s,
                table,
                "ID",
                ids,
                size=400,
                columns="ID NAME RUNNING_STATE ON_TIME OFF_TIME".split(),
                root=parents,
            )
            print(table, len(ids), len(rows))


if __name__ == "__main__":
    asyncio.run(run())
