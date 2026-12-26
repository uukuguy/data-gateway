"""Collect an offline four-station Anhui study including external line terminals."""

import asyncio
import os
from .national_case_evidence import batches, setup, TOPO, NODE, ENDS, LINE, PARAM
from .national_week_capture import OUT, save
from epri_national_dispatch_bus.grid_model import FAMILIES

BASE = OUT / "anhui-local"
ST = ["011234000000" + x for x in ("24", "11", "05", "13")]


async def run():
    os.umask(0o077)
    BASE.mkdir(exist_ok=True)
    failures = {}
    async with setup() as s:

        async def get(table, field, ids, cols=None):
            try:
                return await batches(
                    s, table, field, ids, size=300, root=BASE, columns=cols
                )
            except ValueError as e:
                failures[table] = str(e)
                print("failed", table, e)
                return []

        stations = await get("SG_CON_SUBSTATION_B", "ID", ST)
        print([r["NAME"] for r in stations])
        ends = await get(ENDS, "ST_ID", ST)
        ids = {r["LINE_ID"] for r in ends}
        await get(LINE, "ID", ids)
        await get(PARAM, "ID", ids)
        ends = await get(ENDS, "LINE_ID", ids)
        devices = {r["ID"] for r in ends}
        for name in [
            "breaker",
            "disconnector",
            "busbar",
            "load",
            "generator",
            "capacitor",
            "reactor",
            "transformer",
        ]:
            table = FAMILIES[name][0]
            rows = await get(table, "ST_ID", ST)
            keys = {r["ID"] for r in rows}
            devices.update(keys)
            if name == "transformer":
                wd = await get("SG_DEV_TRANSFMWD_B", "TRANSFM_ID", keys)
                devices.update(r["ID"] for r in wd)
                for suffix in ["P", "P_EXTEND", "P_THRWINDING"]:
                    await get("SG_DEV_PWRTRANSFM_" + suffix, "ID", keys)
        links = await get(TOPO, "ID", devices)
        nodes = {
            r[k]
            for r in links
            for k in ["FIRST_NODE_ID", "SECOND_NODE_ID"]
            if r[k] and str(r[k]).strip("0")
        }
        await get(NODE, "ID", nodes)
        save(
            BASE / "scope.json",
            dict(
                stations=stations,
                devices=sorted(devices),
                nodes=sorted(nodes),
                failures=failures,
            ),
        )


if __name__ == "__main__":
    asyncio.run(run())
