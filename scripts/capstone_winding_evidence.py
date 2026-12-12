"""Compare winding and transformer station paths without exporting source keys."""

import re
import time
from collections import Counter

from scripts.capstone_equipment_evidence import SITES
from scripts.capstone_region_evidence import execute
from scripts.capstone_winding_minutes import verify_control
from scripts.capstone_year_boundary import verify_year_boundary

SCHEMA = "SG_DATACENTER."
W = "SG_DEV_TRANSFMWD_B"
X = "SG_DEV_PWRTRANSFM_B"
H = "SG_DEV_TRANSFMWD_H1_MEA_"
KINDS = {"transformer": (X, "1311", "PWRTRANSFM"), "winding": (W, "1312", "TRANSFMWD")}


def physical(meta, table, storage="data"):
    ((name,),) = meta.execute(
        "SELECT physical_name FROM _dg_tables WHERE source_schema=? AND source_table=? AND storage=?",
        (SCHEMA[:-1], table, storage),
    ).fetchall()
    assert re.fullmatch("t_[0-9a-f]+", name)
    return name


def unique(rows):
    result = {}
    for key, *fields in rows:
        if not key or key in result or not all(fields):
            raise ValueError("missing or ambiguous equipment relationship")
        result[key] = tuple(fields)
    return result


def inventory(meta, db, grids):
    assert 0 < len(grids) <= 100
    marks = ",".join("?" * len(grids))
    sites = []
    for kind, (table, field) in SITES.items():
        name = physical(meta, table.split(".")[1])
        sites.extend(
            db.execute(
                f"SELECT ID,?,{field} FROM {name} WHERE {field} IN ({marks})",
                (kind, *grids),
            )
        )
    owners = unique(sites)
    assert 0 < len(owners) <= 2000
    marks = ",".join("?" * len(owners))
    # A second owner outside the requested grids is still ambiguous.
    resolved = []
    for kind, (table, field) in SITES.items():
        name = physical(meta, table.split(".")[1])
        resolved.extend(
            db.execute(
                f"SELECT ID,?,{field} FROM {name} WHERE ID IN ({marks})",
                (kind, *owners),
            )
        )
    assert unique(resolved) == owners
    w, x = physical(meta, W), physical(meta, X)
    transformers = unique(
        db.execute(f"SELECT ID,ST_ID FROM {x} WHERE ST_ID IN ({marks})", tuple(owners))
    )
    # Keep both paths in scope even if only one of them reaches the region.
    rows = db.execute(
        f"SELECT w.ID,w.ST_ID,w.TRANSFM_ID,x.ST_ID FROM {w} w LEFT JOIN {x} x ON x.ID=w.TRANSFM_ID WHERE w.ST_ID IN ({marks}) OR x.ST_ID IN ({marks}) LIMIT 10001",
        (*owners, *owners),
    )
    windings = unique(rows)
    assert 0 < len(windings) <= 10000
    for site, parent, other in windings.values():
        if site not in owners or transformers.get(parent) != (other,):
            raise ValueError("unresolved or cross-region winding path")
    return owners, transformers, windings


def outside_control(meta, db, key, grids):
    w, x = physical(meta, W), physical(meta, X)
    ((site, other),) = db.execute(
        f"SELECT w.ST_ID,x.ST_ID FROM {w} w JOIN {x} x ON x.ID=w.TRANSFM_ID WHERE w.ID=?",
        (key,),
    ).fetchall()
    assert site and site == other
    matches = []
    for table, field in SITES.values():
        name = physical(meta, table.split(".")[1])
        matches.extend(db.execute(f"SELECT {field} FROM {name} WHERE ID=?", (site,)))
    ((grid,),) = matches
    assert grid and grid not in grids


def definitions(meta, kind):
    table, code, name = KINDS[kind]
    obj, meas, unit = (
        physical(meta, t, "metadata")
        for t in ("SG_META_OBJECT", "SG_SYS_MEAS_B", "SG_DIC_MEASTYPE")
    )
    assert meta.execute(
        f"SELECT NAME_ENG,EFFECT_FLAG FROM {obj} WHERE CODE=?", (code,)
    ).fetchall() == [(name, "Y")]
    result = {}
    for key, label, descr, dimension in meta.execute(
        f"SELECT m.MEAS_ID,m.NAME_CHN,m.DESCR,u.DIMENSION FROM {meas} m LEFT JOIN {unit} u ON u.CODE=m.MEAS_TYPE WHERE m.OBJ_ID=? AND m.TABLE_NAME_ENG=?",
        (code, table),
    ):
        assert key and key not in result
        result[key] = (
            label or descr,
            dimension,
            any("作废" in str(v) for v in (label, descr)),
        )
    assert result
    return result


def compare_paths(rows, expected):
    result = unique(
        (r["t.ID"], r["t.ST_ID"], r["t.TRANSFM_ID"], r["parent.ST_ID"])
        for r in rows
        if r["t.TRANSFM_ID"] == r["parent.ID"]
    )
    if result != expected or len(rows) != len(expected):
        raise ValueError("winding and transformer paths differ from source")


def check_edges(detail, ref, targets, *, gap=None):
    assert detail["object"]["object_ref"] == ref
    assert [g["reason"] for g in detail["gaps"]] == ([gap] if gap else [])
    assert detail["electrical_topology_verified"] is False
    assert len(detail["relations"]) == len(targets)
    assert {r["relation"] for r in detail["relations"]} == targets.keys()
    for r in detail["relations"]:
        field, target = targets[r["relation"]]
        assert r["status"] == "resolved" and not r["unavailable_target_types"]
        assert (
            r["source_evidence"]["field"] == field
            and r["source_evidence"]["value"] == target["object_id"]
        )
        (match,) = r["targets"]
        assert match["object_ref"] == target


def check_definitions(page, ref, expected, native):
    kind = ref["object_type"]
    assert page["object"]["object_ref"] == ref and page["next_offset"] is None
    actual = {}
    options = {}
    for m in page["metrics"]:
        key = m["measurement_id"]
        assert key not in actual and m["window_data_verified"] is False
        assert m["source_evidence"]["key"] == dict(OBJ_ID=KINDS[kind][1], MEAS_ID=key)
        actual[key] = (m["name"], m["unit"], m["obsolete"])
        assert ("unit_not_confirmed" in m["gaps"]) == (not m["unit"])
        if native:
            assert m["measurement_object_type"] == KINDS[kind][1]
            assert m["bus_binding_verified"] is False
        elif kind == "transformer" or m["obsolete"]:
            assert not m["query_options"]
        else:
            (opt,) = m["query_options"]
            assert opt["sample_seconds"] == 60 and opt["available_partition_years"] == [
                2024,
                2025,
            ]
            metric = opt["metric_ref"]
            assert metric["object_ref"] == ref and metric["measurement_id"] == key
            assert (
                metric["revision"] == page["definition_revision"]
                and metric["measurement_object_type"] == "1312"
            )
            options[key] = metric
    if actual != expected:
        raise ValueError("metric identity, status or unit differs")
    return options


def indexed_probe(db, table, keys):
    sql = f"SELECT 1 FROM {table} WHERE ID=? LIMIT 1"
    plan = db.execute("EXPLAIN QUERY PLAN " + sql, (next(iter(keys)),)).fetchall()
    if not any("SEARCH " in row[3] and "ID=?" in row[3] for row in plan):
        raise ValueError("winding probe needs an ID index")
    return {key for key in keys if db.execute(sql, (key,)).fetchone()}


async def check_windings(call, gateway, source, root, grids, meta, db):
    def ref(kind, key):
        return dict(source_instance=source, object_type=kind, object_id=key)

    deadline = time.monotonic() + 15
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
    try:
        owners, transformers, windings = inventory(meta, db, grids)
        partitions = {year: physical(meta, H + str(year)) for year in (2024, 2025)}
        hits = {
            year: indexed_probe(db, table, windings)
            for year, table in partitions.items()
        }
    finally:
        db.set_progress_handler(None, 0)
    assert not any(hits.values())
    conflicts = {k: v for k, v in windings.items() if v[0] != v[2]}
    assert 0 < len(conflicts) <= 20
    samples = conflicts.copy()
    for kind in SITES:
        key = next(
            k
            for k, (site, _, other) in sorted(windings.items())
            if site == other and owners[site][0] == kind
        )
        samples[key] = windings[key]
    request = dict(
        table=SCHEMA + W,
        columns=["t.ID", "t.ST_ID", "t.TRANSFM_ID", "parent.ID", "parent.ST_ID"],
        filters=[dict(field="t.ID", op="in", value=sorted(samples))],
        joins=[
            dict(
                table=SCHEMA + X,
                alias="parent",
                kind="left",
                left="t.TRANSFM_ID",
                right="parent.ID",
            )
        ],
        limit=len(samples),
    )
    compare_paths(await execute(call, request, require_index=True), samples)

    async def edges(obj, **targets):
        detail = await call("epri-catalog", "get_business_object", object_ref=obj)
        check_edges(detail, obj, targets)

    checked = set()
    for key, (site, parent, other) in samples.items():
        obj = ref("winding", key)
        targets = dict(
            transformer=("TRANSFM_ID", ref("transformer", parent)),
            station=("ST_ID", ref(owners[site][0], site)),
        )
        await edges(obj, **targets)
        reason = "winding_station_conflict" if site != other else None
        detail = await gateway("get_business_object", object_ref=obj, partial=reason)
        check_edges(detail, obj, targets, gap=reason)
        check = detail["station_check"]
        assert check["status"] == ("conflict" if reason else "consistent")
        assert check["auto_selected"] is False
        assert check["winding_station_ref"] == targets["station"][1]
        assert check["transformer_ref"] == targets["transformer"][1]
        assert check["transformer_station_status"] == "resolved"
        assert check["transformer_station_ref"] == ref(owners[other][0], other)
        assert check["transformer_station_evidence"] == dict(
            table=SCHEMA + X, field="ST_ID", value=other
        )
        await edges(
            ref("transformer", parent), station=("ST_ID", ref(owners[other][0], other))
        )
        for station in (site, other):
            if station not in checked:
                kind, grid = owners[station]
                await edges(
                    ref(kind, station), grid=(SITES[kind][1], ref("grid", grid))
                )
                checked.add(station)

    defs = {kind: definitions(meta, kind) for kind in KINDS}
    versions = set()

    async def metrics(kind, key):
        obj = ref(kind, key)
        native = await call("epri-catalog", "list_object_metrics", object_ref=obj)
        check_definitions(native, obj, defs[kind], True)
        mapped = await gateway("list_object_metrics", object_ref=obj)
        versions.add(mapped["definition_revision"])
        assert len(versions) == 1
        return check_definitions(mapped, obj, defs[kind], False)

    sample = next(iter(sorted(conflicts)))
    await metrics("transformer", windings[sample][1])
    negative = await metrics("winding", sample)
    assert negative
    annual = []
    controls = set()
    for year, table in partitions.items():
        key, code = db.execute(
            f"SELECT ID,MEAS_TYPE FROM {table} ORDER BY ID,MEAS_TYPE LIMIT 1"
        ).fetchone()
        assert key not in windings and code in negative
        outside_control(meta, db, key, grids)
        positive = await metrics("winding", key)
        for metric, found in [(negative[code], False), (positive[code], True)]:
            identity = metric["object_ref"]["object_id"]
            expected = dict(
                db.execute(
                    f"SELECT DATASOURCE_ID,count(*) FROM {table} WHERE ID=? AND MEAS_TYPE=? GROUP BY DATASOURCE_ID",
                    (identity, code),
                )
            )
            assert bool(expected) == found
            request = dict(
                table=SCHEMA + H + str(year),
                group_by=["t.DATASOURCE_ID"],
                filters=[
                    dict(field="t.ID", op="eq", value=identity),
                    dict(field="t.MEAS_TYPE", op="eq", value=code),
                ],
                aggregates=[{"op": "count", "field": "*", "as": "records"}],
                limit=10,
            )
            rows = await execute(call, request, require_index=True)
            assert (
                len(rows) == len(expected)
                and {r["t.DATASOURCE_ID"]: r["records"] for r in rows} == expected
            )
            data = await gateway(
                "get_metric_availability",
                metric_ref=metric,
                start_year=year,
                end_year=year,
            )
            assert (
                data["source_revision"] == metric["revision"] and data["scan_complete"]
            )
            assert (
                data["native_sample_seconds"] == 60
                and data["record_interval_seconds"] == 3600
            )
            assert (
                not data["continuous_coverage_verified"]
                and not data["non_null_samples_verified"]
            )
            (entry,) = data["years"]
            assert entry["year"] == year and entry["source_table"] == request["table"]
            assert entry["status"] == (
                "records_found" if found else "no_matching_records"
            )
            assert (
                len(entry["sources"]) == len(expected)
                and {r["source_id"]: r["record_count"] for r in entry["sources"]}
                == expected
            )
        quality, source_id = await verify_control(
            call,
            gateway,
            db,
            table,
            key,
            code,
            defs["winding"][code][1],
            positive[code],
            entry,
        )
        controls.add((key, code, source_id))
        assert len(controls) == 1
        annual.append(
            dict(
                year=year,
                local_ids_checked=len(windings),
                local_ids_with_records=len(hits[year]),
                outside_sample_records=sum(expected.values()),
                outside_sample_quality=quality,
            )
        )
    return dict(
        grids=len(grids),
        transformers=len(transformers),
        windings=len(windings),
        transformer_ids_without_windings=len(
            transformers.keys() - {v[1] for v in windings.values()}
        ),
        winding_station_types=dict(Counter(owners[v[0]][0] for v in windings.values())),
        station_conflicts=len(conflicts),
        grid_conflicts=sum(
            owners[s][1] != owners[t][1] for s, _, t in conflicts.values()
        ),
        root_to_descendant_conflicts=sum(
            owners[s][1] == root and owners[t][1] != root
            for s, _, t in conflicts.values()
        ),
        paths_verified=len(samples),
        gateway_conflicts_verified=len(conflicts),
        gateway_consistent_verified=len(samples) - len(conflicts),
        transformer_definitions=len(defs["transformer"]),
        winding_definitions=len(defs["winding"]),
        mapped_winding_definitions=len(negative),
        winding_units_unconfirmed=sum(not row[1] for row in defs["winding"].values()),
        local_annual_rows_verified_by_index=True,
        annual=annual,
        same_outside_control_across_years=True,
        outside_calendar_year_bounds_verified=True,
        outside_year_boundary=await verify_year_boundary(
            gateway,
            positive[code],
            db,
            [partitions[2024], partitions[2025]],
            [source_id],
            defs["winding"][code][1],
            table_prefix=SCHEMA + H,
            previous_hour_present=True,
        ),
        topology_verified=False,
        continuous_coverage_verified=False,
    )
