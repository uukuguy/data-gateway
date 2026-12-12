"""Verify the current generator inventory without exporting business identifiers."""

from collections import Counter
import re

from scripts.capstone_region_evidence import execute

UNIT = "SG_DATACENTER.SG_DEV_GENERATOR_B"
SITES = {
    "plant": ("SG_DATACENTER.SG_CON_PLANT_B", "CONNECTIVE_PG_ID"),
    "substation": ("SG_DATACENTER.SG_CON_SUBSTATION_B", "PG_ID"),
}


def request(keys):
    columns = ["t.ID", "t.ST_ID"]
    joins = []
    for alias, (table, field) in SITES.items():
        columns.extend([alias + ".ID", alias + "." + field])
        joins.append(
            dict(
                table=table,
                alias=alias,
                kind="left",
                left="t.ST_ID",
                right=alias + ".ID",
            )
        )
    return dict(
        table=UNIT,
        columns=columns,
        joins=joins,
        filters=[dict(field="t.ID", op="in", value=keys)],
        limit=len(keys),
    )


def ownership(rows, keys, grids):
    result = {}
    for row in rows:
        key, site = row["t.ID"], row["t.ST_ID"]
        if not key or key in result or not site:
            raise ValueError("duplicate or missing generator or station identity")
        targets = []
        for alias, (_, field) in SITES.items():
            target, grid = row[alias + ".ID"], row[alias + "." + field]
            if target is None and grid is None:
                continue
            if target != site or not grid:
                raise ValueError("inconsistent station relationship")
            targets.append((alias, site, grid))
        if len(targets) != 1:
            raise ValueError("missing or ambiguous station")
        if targets[0][2] not in grids:
            raise ValueError("outside verified region")
        result[key] = targets[0]
    if set(result) != set(keys) or len(result) != len(keys):
        raise ValueError("inventory differs")
    return result


def reference(meta, db, keys):
    def physical(name):
        ((table,),) = meta.execute(
            "SELECT physical_name FROM _dg_tables WHERE source_schema=? AND source_table=? AND storage='data'",
            name.split("."),
        ).fetchall()
        assert re.fullmatch("t_[a-f0-9]+", table)
        return table

    # Resolve both site types separately so collisions remain visible.
    marks = ",".join("?" for _ in keys)
    result = {}
    for alias, (table, field) in SITES.items():
        sql = (
            f"SELECT u.ID,s.ID,s.{field} FROM {physical(UNIT)} u "
            f"JOIN {physical(table)} s ON s.ID=u.ST_ID WHERE u.ID IN ({marks})"
        )
        for key, site, grid in db.execute(sql, sorted(keys)):
            if key in result:
                raise ValueError("multiple source owners")
            result[key] = (alias, site, grid)
    if result.keys() != keys:
        raise ValueError("unresolved source owner")
    return result


async def check_equipment(call, source, root, grids, units, meta, db):
    expected = reference(meta, db, units)
    assert units and root in grids
    for table, fields in [
        (UNIT, {"ID", "ST_ID"}),
        *[(t, {"ID", f}) for t, f in SITES.values()],
    ]:
        schema = await call("epri-query", "describe_data_table", table=table)
        assert schema["table_ref"] == table
        assert fields <= {c["name"] for c in schema["columns"]}
    keys = sorted(units)
    actual = {}
    batches = []
    for offset in range(0, len(keys), 100):
        batch = keys[offset : offset + 100]
        rows = await execute(call, request(batch), require_index=True)
        actual.update(ownership(rows, batch, grids))
        batches.append(len(rows))
    if actual != expected:
        raise ValueError("source and structured relationships differ")

    # Sample both direct and descendant paths through the independent catalog.
    for direct in (True, False):
        key = next(k for k in keys if (actual[k][2] == root) == direct)
        kind, site, grid = actual[key]
        for obj, identity, relation, target, target_id, field in (
            ("generator", key, "station", kind, site, "ST_ID"),
            (kind, site, "grid", "grid", grid, SITES[kind][1]),
        ):
            ref = dict(source_instance=source, object_type=obj, object_id=identity)
            detail = await call("epri-catalog", "get_business_object", object_ref=ref)
            assert detail["object"]["object_ref"] == ref and not detail["gaps"]
            (edge,) = detail["relations"]
            assert edge["relation"] == relation and edge["status"] == "resolved"
            assert not edge["unavailable_target_types"]
            evidence = edge["source_evidence"]
            assert evidence["field"] == field and evidence["value"] == target_id
            (match,) = edge["targets"]
            assert match["object_ref"] == dict(
                source_instance=source, object_type=target, object_id=target_id
            )
    direct = sum(grid == root for _, _, grid in actual.values())
    return dict(
        grids=len(grids),
        generators=len(actual),
        batches=batches,
        indexed_batches_without_full_scan=len(batches),
        direct=direct,
        descendants=len(actual) - direct,
        sites=len(set(actual.values())),
        by_station_type=dict(Counter(v[0] for v in actual.values())),
        catalog_paths_sampled=2,
        historical_membership_verified=False,
        operating_status_verified=False,
        measurement_coverage_verified=False,
    )
