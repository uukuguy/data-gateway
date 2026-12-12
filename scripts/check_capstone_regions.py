"""Read-only Capstone checks for the pinned local SQLite business copy."""

import asyncio
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from scripts.capstone_sqlite_evidence import watch_copy
from scripts.evaluate_capstone_gateway import ROOT, DataGatewayMcp
from scripts.validate_capstone_local_architecture import POLICY

STATE = ROOT / "runtime/integration/service"
COPY = ROOT / "runtime/sqlite/offline-baseline-20261026"


def load(path):
    return json.loads(path.read_text())


def binding():
    bound = load(STATE / "providers/grid-default/active-binding.json")
    applied = load(STATE / ".gateway.applied.json")["database"]
    manifest = load(COPY / "manifest.json")
    assert bound["name"] == "sqlite" and manifest["complete"]
    assert applied["snapshot_id"] == manifest["snapshot_id"]
    for part in ("data", "metadata"):
        assert Path(applied[part + "_path"]).resolve() == COPY / (part + ".sqlite")
    return bound, applied["source_id"], applied["snapshot_id"]


def readonly(name):
    return closing(sqlite3.connect((COPY / name).as_uri() + "?mode=ro", uri=True))


def expected_ids():
    """Independent reference sets. Do not export rows or identifiers."""
    with readonly("metadata.sqlite") as meta:

        def table(name):
            row = meta.execute(
                "SELECT physical_name FROM _dg_tables WHERE source_schema='SG_DATACENTER' "
                "AND storage='data' AND source_table=?",
                (name,),
            ).fetchone()
            assert row and re.fullmatch("t_[a-f0-9]+", row[0])
            return row[0]

        grid, station, plant, generator = map(
            table,
            [
                "SG_CON_PWRGRID_B",
                "SG_CON_SUBSTATION_B",
                "SG_CON_PLANT_B",
                "SG_DEV_GENERATOR_B",
            ],
        )
    with readonly("data.sqlite") as db:

        def descendants(root):
            return {
                str(row[0])
                for row in db.execute(
                    f"WITH RECURSIVE tree(id) AS (SELECT ID FROM {grid} WHERE ID=? "
                    f"UNION SELECT g.ID FROM {grid} g JOIN tree t ON g.PARENT_ID=t.id) SELECT id FROM tree",
                    (root,),
                )
            }

        ((beijing,),) = db.execute(
            f"SELECT ID FROM {grid} WHERE NAME=?", ("北京电网",)
        ).fetchall()
        north = descendants("0101990101")
        local = descendants(beijing)
        parents = defaultdict(list)
        for name, field in ((plant, "CONNECTIVE_PG_ID"), (station, "PG_ID")):
            for key, owner in db.execute(
                f"SELECT ID,{field} FROM {name} WHERE ID IS NOT NULL"
            ):
                parents[key].append(str(owner))
        sites = {
            key
            for key, owners in parents.items()
            if len(owners) == 1 and owners[0] in local
        }
        units = {
            str(key)
            for key, site in db.execute(f"SELECT ID,ST_ID FROM {generator}")
            if site in sites
        }
    assert str(beijing) in local <= north and units
    return str(beijing), north, local, units


async def verified_inventory(initial, evidence):
    path = ROOT / "runtime/connections/local-integration.json"
    assert load(path)["url"] == "http://127.0.0.1:18001/mcp"
    assert binding() == initial
    evidence.check()
    source = initial[1]
    client = DataGatewayMcp(path, POLICY)
    catalog = await client.prepare()
    assert "progressive" in catalog
    assert catalog["instance"]["instance_id"] == "3db5bb96-2c27-4d97-8584-346bc4a18656"
    beijing, north, local, units = expected_ids()
    evidence.check()
    snapshots = set()
    checks = []

    async def call(tool, reject=None, **args):
        evidence.check()
        reply = await client.call("data_gateway_" + tool, args, catalog)
        evidence.check()
        packet = reply["structuredContent"]
        if reject:
            assert packet["status"] == "error" and not packet.get("data")
            assert packet["gaps"][0]["reason"] == reject, packet["gaps"][0]["reason"]
        else:
            assert packet["status"] == "ok" and not reply.get("isError"), tool
        provenance = packet["provenance"]
        if tool == "resolve_region_scope":
            assert provenance["source_database_contacted"] is False
        else:
            assert (
                provenance["database_driver"] == "sqlite"
                and provenance["source_instance"] == source
            )
            snapshots.add(json.dumps(provenance["metadata_snapshot"], sort_keys=True))
            assert len(snapshots) == 1
        checks.append(
            dict(tool=tool, offset=args.get("offset", 0), outcome=reject or "ok")
        )
        return packet.get("data")

    async def pages(scope, expected, limit, parent=None):
        inventory = parent is not None
        tool, field, kind = (
            ("list_region_objects", "objects", "generator")
            if inventory
            else ("get_region_members", "members", "grid")
        )
        seen = set()
        args = dict(scope=scope, limit=limit)
        if inventory:
            args["object_type"] = kind
        for offset in range(0, len(expected), limit):
            page = await call(tool, offset=offset, **args)
            revision = args.setdefault("expected_scope_ref", page["scope_ref"])
            assert revision and page["scope_ref"] == revision
            assert page["total_" + field] == len(expected)
            assert (
                page["operating_status_verified"] is False
                and page["historical_membership_verified"] is False
            )
            if inventory:
                assert (
                    page["region_scope_ref"] == parent and page["scope_ref"] != parent
                )
                assert page["electrical_model_complete"] is False
            else:
                assert page["directory_membership_verified"] is True
                assert page["measurement_coverage_verified"] is False
                assert page["definition"]["statistical_basis"] is None
            rows = page[field]
            assert len(rows) == min(limit, len(expected) - offset)
            for row in rows:
                ref = row["object_ref"]
                assert ref["source_instance"] == source and ref["object_type"] == kind
                key = ref["object_id"]
                assert key in expected and key not in seen
                assert row["source_evidence"]["key"]["ID"] == key
                seen.add(key)
            assert page["next_offset"] == (
                len(seen) if len(seen) < len(expected) else None
            )
        assert seen == expected
        return args["expected_scope_ref"], seen

    definition = await call("resolve_region_scope", scope="华北")
    assert (
        definition["statistical_basis"] is None
        and definition["statistical_basis_required_separately"]
    )
    assert not definition["data_coverage_verified"]
    north_ref, _ = await pages("华北", north, 100)
    found = await call("find_business_objects", object_type="grid", name="北京电网")
    (obj,) = found["objects"]
    grid = obj["object_ref"]
    assert grid == dict(object_type="grid", object_id=beijing, source_instance=source)
    detail = await call("get_business_object", object_ref=grid)
    assert (
        detail["object"]["object_ref"] == grid
        and not detail["electrical_topology_verified"]
    )
    local_ref, grids = await pages(grid, local, 10)
    assert local_ref != north_ref
    await call(
        "get_region_members",
        scope=grid,
        limit=10,
        offset=10,
        expected_scope_ref=north_ref,
        reject="region_scope_changed",
    )
    _, inventory = await pages(grid, units, 80, local_ref)
    await call(
        "list_region_objects",
        scope=grid,
        object_type="generator",
        limit=80,
        offset=80,
        expected_scope_ref=local_ref,
        reject="inventory_scope_changed",
    )
    assert binding() == initial
    receipt = dict(
        scope="local_sqlite_copy",
        model_called=False,
        snapshot=initial[2],
        north_members=len(north),
        city_members=len(local),
        generators=len(units),
        reference_sets_match=True,
        statistical_basis_selected=False,
        measurement_coverage_verified=False,
        calls=checks,
    )
    return receipt, grids, inventory


async def evaluate():
    initial = binding()
    with watch_copy(initial[1], COPY) as evidence:
        receipt, _, _ = await verified_inventory(initial, evidence)
        return receipt


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(evaluate()), ensure_ascii=False, indent=2))
