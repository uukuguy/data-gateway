"""Check alternate terminal tables separately. Never splice node spaces across topologies."""

import asyncio
import json
from collections import defaultdict
from epri_national_dispatch_bus.grid_model import PORTS, valid, TOPOLOGIES
from .national_case_evidence import ROOT, TOPO, NODE, ENDS, batches, setup


def unresolved():
    lines = defaultdict(list)
    links = defaultdict(list)
    for folder, target, key in ((ENDS, lines, "LINE_ID"), (TOPO, links, "ID")):
        for f in (ROOT / folder).glob("*.json"):
            for row in json.loads(f.read_text())["rows"]:
                target[row[key]].append(row)
    ids = set()
    for ends in lines.values():
        ports = []
        for end in ends:
            rows = links[end["ID"]]
            if len(rows) != 1:
                break
            fields = [str(rows[0][p]) for p in PORTS if valid(rows[0].get(p))]
            if len(fields) != 1:
                break
            ports.extend(fields)
        if len(ports) != 2 or len(set(ports)) != 2:
            ids.update(e["ID"] for e in ends)
    return ids


async def run():
    ids = unresolved()
    async with setup() as s:
        for name, table in TOPOLOGIES.items():
            if table == TOPO:
                continue
            folder = ROOT / "alternates" / name
            folder.mkdir(parents=True, exist_ok=True)
            links = await batches(s, table, "ID", ids, root=folder)
            nodes = {str(row[p]) for row in links for p in PORTS if valid(row.get(p))}
            await batches(s, NODE, "ID", nodes, root=folder)


if __name__ == "__main__":
    asyncio.run(run())
