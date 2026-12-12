"""Compare generator definitions, keeping definitions separate from window evidence."""

import re

from scripts.capstone_equipment_evidence import UNIT, reference


def definitions(meta):
    def physical(name):
        ((table,),) = meta.execute(
            "SELECT physical_name FROM _dg_tables WHERE source_schema='SG_DATACENTER' "
            "AND source_table=? AND storage='metadata'",
            (name,),
        ).fetchall()
        assert re.fullmatch("t_[a-f0-9]+", table)
        return table

    objects = physical("SG_META_OBJECT")
    measures = physical("SG_SYS_MEAS_B")
    units = physical("SG_DIC_MEASTYPE")
    ((code, active),) = meta.execute(
        f"SELECT CODE,EFFECT_FLAG FROM {objects} WHERE NAME_ENG='GENERATOR'"
    ).fetchall()
    assert (code, active) == ("1101", "Y")
    rows = meta.execute(
        f"SELECT m.OBJ_ID,m.MEAS_ID,m.NAME_CHN,m.DESCR,u.DIMENSION FROM {measures} m "
        f"LEFT JOIN {units} u ON u.CODE=m.MEAS_TYPE WHERE m.TABLE_NAME_ENG=?",
        (UNIT.split(".")[1],),
    )
    valid = {}
    excluded = set()
    for obj, key, name, description, unit in rows:
        if obj != code:
            excluded.add(key)
            continue
        if not key or key in valid:
            raise ValueError("ambiguous generator definition or unit")
        valid[key] = (
            name or description,
            unit,
            any("作废" in str(x) for x in (name, description)),
        )
    assert valid and excluded - valid.keys()
    return valid, excluded


def compare(page, ref, expected, native):
    assert page["object"]["object_ref"] == ref and page["next_offset"] is None
    actual = {}
    for metric in page["metrics"]:
        key = metric["measurement_id"]
        assert key not in actual and metric["window_data_verified"] is False
        assert metric["source_evidence"]["key"] == {"OBJ_ID": "1101", "MEAS_ID": key}
        assert ("unit_not_confirmed" in metric["gaps"]) == (not metric["unit"])
        if native:
            assert metric["measurement_object_type"] == "1101"
            assert metric["bus_binding_verified"] is False
        else:
            assert page["definition_revision"]
            assert metric["query_options"] == []
            assert metric["queryability"] == "not_mapped_or_obsolete"
        actual[key] = (metric["name"], metric["unit"], metric["obsolete"])
    if actual != expected:
        raise ValueError("metric identity, label, unit or status differs")


async def check_definitions(call, gateway, source, root, units, meta, db):
    expected, excluded = definitions(meta)
    owners = reference(meta, db, units)
    foreign = min(excluded - expected.keys())
    for direct in (True, False):
        key = next(k for k in sorted(units) if (owners[k][2] == root) == direct)
        ref = dict(source_instance=source, object_type="generator", object_id=key)
        for native in (True, False):

            async def lookup(**args):
                if native:
                    return await call(
                        "epri-catalog", "list_object_metrics", object_ref=ref, **args
                    )
                return await gateway(object_ref=ref, **args)

            compare(await lookup(), ref, expected, native)
            compare(await lookup(measurement_id=foreign), ref, {}, native)
    return dict(
        inventory_size=len(units),
        generator_objects_sampled=2,
        definitions_per_object=len(expected),
        excluded_foreign_codes=len(excluded),
        missing_unit_count=sum(not v[1] for v in expected.values()),
        active_unmapped_count=sum(not v[2] for v in expected.values()),
        window_queried=False,
        coverage_verified=False,
    )
