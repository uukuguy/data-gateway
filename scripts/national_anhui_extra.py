"""Archive alternate node namespaces separately and retry the earth switch query."""

import os
import asyncio
import json
from .national_anhui_local import BASE, ST, TOPO, setup, batches
from .national_week_devices import records
from .national_case_evidence import query
from .national_week_capture import save, SOURCE


async def run():
    os.umask(0o077)
    missing = set(json.loads((BASE / "scope.json").read_text())["devices"]) - {
        r["ID"] for r in records(BASE / TOPO)
    }
    async with setup() as s:
        for suffix in ["_SG", "_MULTIPORT"]:
            await batches(s, TOPO + suffix, "ID", missing, root=BASE)
        table = "SG_DEV_GROUNDDIS_B"
        path = BASE / "ground.json"
        if not path.exists():
            d = await query(
                s,
                table,
                [
                    "ID",
                    "ST_ID",
                    "NAME",
                    "VOLTAGE_TYPE",
                    "RUNNING_STATE",
                    "NORMAL_STATE",
                ],
                [dict(field="ST_ID", op="in", value=ST)],
            )
            if d["source"] != SOURCE or any(r["ST_ID"] not in ST for r in d["rows"]):
                raise ValueError("scope")
            save(path, d)
        ids = [r["ID"] for r in json.loads(path.read_text())["rows"]]
        print("ground", len(ids))
        if ids:
            folder = BASE / "ground"
            folder.mkdir(exist_ok=True)
            await batches(s, TOPO, "ID", ids, root=folder, size=300)
            from .national_case_evidence import NODE

            nodes = {
                r[k]
                for r in records(folder / TOPO)
                for k in ["FIRST_NODE_ID", "SECOND_NODE_ID"]
                if r.get(k) and str(r[k]).strip("0")
            } - {r["ID"] for r in records(BASE / NODE)}
            await batches(s, NODE, "ID", nodes, root=folder)


if __name__ == "__main__":
    asyncio.run(run())
