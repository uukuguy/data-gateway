"""Read national-only, traceable model evidence. Never use study inputs as source values."""

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import tempfile

from data_gateway.client import connect
from epri_national_dispatch_bus.grid_model import COLUMNS, original_rows

ROOT = Path("runtime/national-grid-cases/observed")
ATLAS = Path("runtime/atlas-replay")
CONNECTION = Path("runtime/connections/sanqu-trial-18007.json")
LINE = "SG_DEV_ACLINE_B"
PARAM = "SG_DEV_ACLINE_P"
ENDS = "SG_DEV_ACLINEEND_B"
TOPO = "SG_CON_PWRGRID_R_TOPO"
NODE = "SG_CON_PWRGRID_P_NODE"


def atlas_fingerprint():
    from epri_national_dispatch_bus.private_replay import database

    with database(ATLAS.resolve()) as db:
        return db.execute("SELECT * FROM manifest").fetchone()[1]


def scopes():
    """Derive membership from the immutable Atlas. No simulator files are inputs."""
    from epri_national_dispatch_bus.private_replay import create_bus, database
    from epri_national_dispatch_bus.grid_case import GRID, VERSION, digest, select_case

    fingerprint = atlas_fingerprint()
    path = ROOT / ("scopes-" + digest([VERSION, fingerprint]) + ".json")
    if not path.exists():
        ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
        with database(ATLAS.resolve()) as db:
            grids = [
                json.loads(payload)["attributes"]
                for (payload,) in db.execute(
                    "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
                    ("model:" + GRID,),
                )
            ]
        entries = []
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            bus = create_bus(tmp, ATLAS)
            for grid in grids:
                if grid["LEVEL"] not in ("国家级", "区域级", "省级"):
                    continue
                key = str(grid["ID"])
                case = select_case(bus.directory_catalog(), key, True, 220, "internal")
                if case["lines"]:
                    entries.append(
                        (
                            dict(
                                grid_id=key,
                                name=grid["NAME"],
                                case_id=digest([VERSION, fingerprint, case]),
                            ),
                            case,
                        )
                    )
            dest = Path(tmp) / "scopes.json"
            dest.write_text(json.dumps(entries, ensure_ascii=False))
            dest.chmod(0o600)
            dest.replace(path)
    for item, case in json.loads(path.read_text()):
        if (
            item["case_id"] != digest([VERSION, fingerprint, case])
            or item["grid_id"] != case["scope"]["id"]
        ):
            raise ValueError("Invalid Atlas scope")
        yield item, case


def setup():
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True, parents=True)
    config = json.loads(CONNECTION.read_text())
    scheme, token = config["headers"]["Authorization"].split(" ", 1)
    if scheme != "Bearer" or not token:
        raise ValueError("Expected bearer connection")
    os.environ["DATA_GATEWAY_TOKEN"] = token
    return connect(None, config["url"])


async def query(session, table, columns, filters, budget=80):
    async def call(tool, **kwargs):
        packet = (await session.call_tool(tool, kwargs)).structuredContent or {}
        if packet.get("status") not in ("ok", "partial"):
            failed = packet.get("data") or {}
            raise ValueError(
                table,
                failed.get("state"),
                failed.get("job_id"),
                (failed.get("error") or {}).get("reason"),
                [g.get("reason") for g in packet.get("gaps", [])],
            )
        return packet["data"]

    data = await call(
        "prepare_national_query",
        table=table,
        columns=columns,
        filters=filters,
        max_source_calls=budget,
        page_size=200,
        wait_seconds=20,
        sync_max_pages=8,
    )
    job = data["job_id"]
    fingerprint = data.get("plan", {}).get("source_fingerprint")
    for _ in range(budget):
        if data["state"] != "paused" or data.get("replan_required"):
            break
        data = await call("advance_national_query", job_id=job, max_pages=8)
    if data["state"] != "succeeded":
        raise ValueError(table, job, data["state"], data.get("error"))
    rows, cursor = [], None
    while len(rows) < data["stored_rows"]:
        page = await call("read_national_result", job_id=job, cursor=cursor, limit=2000)
        rows.extend(original_rows(dict(rows=page["rows"], codes=page["source_codes"])))
        cursor = page.get("next_cursor")
        if not cursor or not page["rows"]:
            break
    if cursor or len(rows) != data["stored_rows"]:
        raise ValueError("Incomplete page", table, job)
    return dict(
        table=table,
        columns=columns,
        filters=filters,
        source=fingerprint,
        job_id=job,
        retrieved=datetime.now(timezone.utc).isoformat(),
        rows=rows,
    )


async def batches(
    session,
    table,
    field,
    ids,
    size=800,
    columns=None,
    extra=None,
    refresh=False,
    root=ROOT,
):
    columns = columns or COLUMNS[table]
    ids = sorted(set(ids))
    folder = root / table
    folder.mkdir(exist_ok=True)
    result = []
    for i in range(0, len(ids), size):
        batch = ids[i : i + size]
        filters = [dict(field=field, op="in", value=batch), *(extra or [])]
        key = hashlib.sha256(
            json.dumps([columns, filters], sort_keys=True).encode()
        ).hexdigest()
        path = folder / (key + ".json")
        if path.exists() and not refresh:
            doc = json.loads(path.read_text())
            if (
                doc["table"] != table
                or doc["filters"] != filters
                or doc["columns"] != columns
                or any(str(row.get(field)) not in batch for row in doc["rows"])
            ):
                raise ValueError("Unexpected cached batch")
        else:
            for attempt in range(5):
                try:
                    doc = await query(session, table, columns, filters)
                    break
                except ValueError as exc:
                    if attempt == 4 or not any(
                        e in str(exc)
                        for e in ("source_timeout", "bridge_unavailable", "source_busy", "source_proxy_error")
                    ):
                        raise
                    await asyncio.sleep(5 * 2**attempt)
            if any(str(r.get(field)) not in batch for r in doc["rows"]):
                raise ValueError("Unexpected source identity")
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(doc, ensure_ascii=False, allow_nan=False))
            temp.replace(path)
        result.extend(doc["rows"])
        print(table, min(i + size, len(ids)), "/", len(ids), len(result), flush=True)
    return result


async def main():
    ids = {r["id"] for _, case in scopes() for r in case["lines"]}
    async with setup() as session:
        await batches(session, PARAM, "ID", ids)
        await batches(session, LINE, "ID", ids)
        ends = await batches(session, ENDS, "LINE_ID", ids)
        links = await batches(session, TOPO, "ID", [r["ID"] for r in ends])
        nodes = {r.get(k) for r in links for k in ("FIRST_NODE_ID", "SECOND_NODE_ID")}
        await batches(
            session, NODE, "ID", [n for n in nodes if n and str(n).strip("0")]
        )


async def transformers():
    from epri_national_dispatch_bus.grid_model import PARAMETERS

    buses = [r["buses"] for _, r in scopes()]
    stations = {r["station_id"] for group in buses for r in group}
    voltage = sorted({r["voltage_code"] for group in buses for r in group})
    async with setup() as session:
        rows = await batches(
            session,
            "SG_DEV_PWRTRANSFM_B",
            "ST_ID",
            stations,
            extra=[dict(field="VOLTAGE_TYPE", op="in", value=voltage)],
        )
        ids = [r["ID"] for r in rows]
        windings = await batches(
            session, "SG_DEV_TRANSFMWD_B", "TRANSFM_ID", ids, size=500
        )
        for param in PARAMETERS["transformer"]:
            await batches(session, param, "ID", ids)
        # Winding and line queries can refer to the same node. Keep their batches independent.
        from epri_national_dispatch_bus.grid_model import valid

        root = ROOT / "winding_topology"
        root.mkdir(exist_ok=True)
        links = await batches(
            session,
            TOPO,
            "ID",
            [str(w["ID"]) for w in windings if valid(w["ID"])],
            root=root,
        )
        nodes = {
            str(r[p])
            for r in links
            for p in ("FIRST_NODE_ID", "SECOND_NODE_ID")
            if valid(r.get(p))
        }
        await batches(session, NODE, "ID", nodes, root=root)


async def settings():
    grids = [item["grid_id"] for item, _ in scopes()]
    async with setup() as session:
        await batches(
            session,
            "SG_CON_PWRGRID_P_POWERFLOW",
            "PG_ID",
            grids,
            columns=["PG_ID", "BAL_MACHINE", "EPS_P", "EPS_Q"],
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    tasks = {"lines": main, "transformers": transformers, "settings": settings}
    parser.add_argument("section", choices=tasks)
    asyncio.run(tasks[parser.parse_args().section]())
