from types import SimpleNamespace
from unittest.mock import patch

from epri_national_dispatch_bus.business_navigation import resolve_business_query


def test_verified_single_source_offers_direct_prepare():
    point = {"user_confirmation_recommended": False, "candidates": [{
        "data_source_id": "source-1", "status": "verified_non_empty",
        "verification_fresh": True, "catalog_changed": False,
    }]}
    atlas = SimpleNamespace(build_data_source_choice_point=lambda *args: point)
    service = SimpleNamespace(binding_atlas=atlas)
    bus = SimpleNamespace(fingerprint="fp", measurements=lambda: service)
    resolved = {
        "object": {"id": "grid-1"},
        "metric": {"MEAS_ID": "metric-1"},
        "missing_inputs": [],
        "next_actions": [],
        "state": "ready_for_binding_lookup",
    }
    with patch(
        "epri_national_dispatch_bus.business_navigation._resolve_business_query",
        return_value=resolved,
    ):
        result = resolve_business_query(
            bus,
            "负荷",
            object_name="安徽",
            start_time="2026-01-01T00:00:00+08:00",
            end_time="2026-01-02T00:00:00+08:00",
        )
    assert result["data_source_origin"] == "verified_atlas_history"
    assert result["next_actions"][0]["arguments"]["data_source_id"] == "source-1"
    assert result["next_actions"][0]["tool"] == "prepare_national_measurement_query"


def test_local_catalog_and_verified_binding_avoid_source(tmp_path):
    import json
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.directory_catalog import normalized

    def no_source(*args):
        raise AssertionError("unexpected source call")

    bus = NationalBus(
        {
            "url": "http://fixture",
            "source_fingerprint": "test",
            "state_path": str(tmp_path),
        },
        call=no_source,
    )
    catalog = bus.directory_catalog()

    def seed(target, records):
        with catalog.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO targets(key,active,updated) VALUES(?,?,?)",
                (target, "gen", catalog.clock()),
            )
            db.executemany(
                "INSERT INTO records VALUES(?,?,?,?)",
                [
                    (target, "gen", str(i), json.dumps(r, ensure_ascii=False))
                    for i, r in enumerate(records)
                ],
            )

    seed(
        "model:SG_CON_PWRGRID_B",
        [
            normalized(
                "objects",
                {"ID": "g", "NAME": "安徽电网"},
                {"ID": "g"},
                "SG_CON_PWRGRID_B",
            )
        ],
    )
    seed(
        "dictionary:metrics",
        [
            normalized(
                "metrics",
                {
                    "MEAS_ID": "m",
                    "NAME_CHN": "风电有功",
                    "OBJ_ID": "0101",
                    "TABLE_NAME_ENG": "SG_CON_PWRGRID_B",
                },
                {"MEAS_ID": "m", "OBJ_ID": "0101"},
            )
        ],
    )
    atlas = bus.measurements().binding_atlas
    atlas.record_observation(
        bus.fingerprint,
        "PwrgridConMeasure",
        "g",
        "m",
        "s",
        status="verified_non_empty",
        point_count=1,
    )
    args = dict(
        object_name="安徽",
        start_time="2026-01-01T00:00:00+08:00",
        end_time="2026-01-02T00:00:00+08:00",
    )
    result = resolve_business_query(bus, "风电有功", **args)
    assert result["next_actions"][0]["arguments"]["data_source_id"] == "s"
    atlas.record_observation(
        bus.fingerprint,
        "PwrgridConMeasure",
        "g",
        "m",
        "s2",
        status="verified_non_empty",
        point_count=1,
    )
    result = resolve_business_query(bus, "风电有功", **args)
    assert result["state"] == "needs_data_source_selection"
    assert {c["data_source_id"] for c in result["choice_points"][-1]["candidates"]} == {
        "s",
        "s2",
    }
    assert result["next_actions"] == []
    selected = bus.discover(
        business_goal="风电有功", preferred_data_source_id="s2", **args
    )
    assert selected["choice_points"][-1]["ranking_basis"] == "explicit_preference"
    assert selected["next_actions"][0]["arguments"]["data_source_id"] == "s2"

    # Advance only the evidence clock, not the catalog, job data, or requested window.
    import time
    future = time.time() + 8 * 86400
    with patch("epri_national_dispatch_bus.binding_atlas.time") as clock:
        clock.time.return_value = future
        expired = resolve_business_query(bus, "风电有功", **args)
    assert expired["binding_evidence"]["recheck_required_count"] == 2
    assert expired["state"] == "ready_for_binding_lookup"
    lookup, = expired["next_actions"]
    assert lookup["tool"] == "discover_national_measurements"
    assert lookup["arguments"]["lookup_source"] is True
    for k in ("start_time", "end_time"):
        assert lookup["arguments"][k] == args[k]
    assert "data_source_id" not in lookup["arguments"]


def test_batch_and_composite_use_local_atlas(tmp_path):
    import json
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.directory_catalog import normalized
    from epri_national_dispatch_bus.business_navigation import resolve_business_queries

    def no_source(*args):
        raise AssertionError("unexpected source call")

    bus = NationalBus(
        {
            "url": "http://fixture",
            "source_fingerprint": "test",
            "state_path": str(tmp_path),
        },
        call=no_source,
    )
    catalog = bus.directory_catalog()

    def seed(target, records):
        with catalog.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO targets(key,active,updated) VALUES(?,?,?)",
                (target, "gen", catalog.clock()),
            )
            db.executemany(
                "INSERT INTO records VALUES(?,?,?,?)",
                [
                    (target, "gen", str(i), json.dumps(row, ensure_ascii=False))
                    for i, row in enumerate(records)
                ],
            )

    seed(
        "model:SG_CON_PWRGRID_B",
        [
            normalized(
                "objects",
                {"ID": "g", "NAME": "安徽电网"},
                {"ID": "g"},
                "SG_CON_PWRGRID_B",
            )
        ],
    )
    seed(
        "dictionary:metrics",
        [
            normalized(
                "metrics",
                {
                    "MEAS_ID": mid,
                    "NAME_CHN": name,
                    "OBJ_ID": "0101",
                    "TABLE_NAME_ENG": "SG_CON_PWRGRID_B",
                },
                {"MEAS_ID": mid, "OBJ_ID": "0101"},
            )
            for mid, name in [("m1", "风电有功"), ("m2", "光伏有功")]
        ],
    )
    for mid in ("m1", "m2"):
        bus.measurements().binding_atlas.record_observation(
            bus.fingerprint,
            "PwrgridConMeasure",
            "g",
            mid,
            "s",
            status="verified_non_empty",
            point_count=1,
        )
    args = dict(
        object_name="安徽",
        start_time="2026-01-01T00:00:00+08:00",
        end_time="2026-01-02T00:00:00+08:00",
    )
    result = resolve_business_queries(bus, ["风电有功", "光伏有功"], **args)
    assert len(result["next_actions"]) == 2
    assert all(
        a["tool"] == "prepare_national_measurement_query"
        for a in result["next_actions"]
    )
    composite = resolve_business_query(bus, "新能源渗透率", **args)
    assert composite["state"] == "needs_component_selection"
    assert (
        composite["composite_guidance"]["tool"] == "analyze_national_measurement_series"
    )
    assert not composite["next_actions"]


def test_grid_registration_is_not_a_generator_binding(tmp_path):
    from epri_national_dispatch_bus.measurements import metric_match_basis
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.directory_catalog import normalized
    from epri_national_dispatch_bus.data_atlas import resolve_object_locally, search_atlas_metrics
    import json

    bus = NationalBus(dict(url="http://fixture", source_fingerprint="test", state_path=str(tmp_path)),
                      call=lambda *_: (_ for _ in ()).throw(AssertionError("unexpected source")))
    catalog = bus.directory_catalog()
    catalog.clock = lambda: 1000
    table = "SG_DEV_GENERATOR_B"
    grid = "SG_CON_PWRGRID_B"
    metric = dict(MEAS_ID="51032001", OBJ_ID="0101", NAME_CHN="含低压分布式口径发受电有功功率",
                  TABLE_NAME_ENG=table)
    with catalog.db() as db:
        for target, item in [
            ("dictionary:metrics", normalized("metrics", metric, {})),
            ("model:" + grid, normalized("objects", dict(ID="g", NAME="安徽电网"), {}, grid)),
        ]:
            db.execute("INSERT INTO targets(key,active,updated) VALUES(?,?,?)", (target, "gen", 1000))
            db.execute("INSERT INTO records VALUES(?,?,?,?)", (target, "gen", "1", json.dumps(item)))
    assert metric_match_basis("GeneratorDevMeasure", table, "0101") is None
    assert metric_match_basis("AclineDevMeasure", "SG_DEV_ACLINE_B", "1210") is None
    # A negative index lookup falls through to a live confirmation.
    bus._live_directory = lambda *a, **kw: dict(rows=[], codes=[], reported_count=0, next_page=None)
    result = bus.search_directory("metrics", table=table, query="51032001")
    assert result["rows"] == []
    scoped = bus.search_directory("metrics", table=grid, queries=["51032001"])
    owner = scoped["rows"][0]["metric_owner"]
    assert owner["object_code"] == "0101" and owner["measurement_method"] == "PwrgridConMeasure"
    assert scoped["query_hits"][0]["rows"][0]["metric_owner"] == owner
    assert bus.measurements()._lookup_metric_definition("GeneratorDevMeasure", "51032001")["rows"] == []
    assert bus.measurements()._lookup_metric_definition("PwrgridConMeasure", "51032001")["reported_count"] == 1
    assert resolve_object_locally(catalog, grid, "安徽省网")["candidates"]
    assert search_atlas_metrics(catalog, "51032001")
    catalog.clock = lambda: 1000 + 86400
    assert not resolve_object_locally(catalog, grid, "安徽省网")["candidates"]
    assert not search_atlas_metrics(catalog, "51032001")


def test_connection_grid_and_dispatch_are_separate_model_links():
    from epri_national_dispatch_bus.business_map import model_relations
    page = dict(rows=[dict(CONNECTIVE_PG_ID="甲网", DCC_ID="乙调")],
                codes=[dict(CONNECTIVE_PG_ID="0101000000", DCC_ID="0021000000")])
    links = model_relations("SG_CON_PLANT_B", page)["object_relations"]
    assert [(r["relation"], r["target_id"]) for r in links] == [
        ("connected_grid", "0101000000"), ("dispatch_organization", "0021000000")]
    translated = dict(rows=[dict(ST_ID="示例厂")], codes=[dict(ST_ID=None)])
    assert "object_relations" not in model_relations("SG_DEV_GENERATOR_B", translated)


def test_table_specific_grid_fields_and_polymorphic_station():
    from epri_national_dispatch_bus.business_map import model_relations

    def links(table, **fields):
        return model_relations(table, dict(rows=[{}], codes=[fields])).get("object_relations", [])

    grid = "0101000001"
    line = "1201" + "0" * 14
    assert links("SG_CON_SECTION_B", PG_ID=grid) == []
    assert links("SG_CON_SECTION_B", GRID_ID=grid, PG_ID="0101000002")[0]["target_id"] == grid
    assert links("SG_DEV_ACLINESEG_B", GRID_ID=line)[0]["target_table"] == "SG_DEV_ACLINE_B"
    assert links("SG_DEV_ACLINESEG_B", GRID_ID=grid) == []
    ends = links("SG_DEV_ACLINE_B", START_ST_ID="0111" + "0"*10, END_ST_ID="0112" + "0"*10)
    assert [r["target_table"] for r in ends] == ["SG_CON_PLANT_B", "SG_CON_SUBSTATION_B"]
    assert all(not r["target_verified"] for r in ends)


def test_dc_conflicting_reference_never_projects_as_system():
    from epri_national_dispatch_bus.business_map import model_relations
    from epri_national_dispatch_bus.directory_projection import project_directory_facts
    table = "SG_DEV_DCLINE_B"
    page = dict(rows=[dict(NAME="示例线")], codes=[dict(ID="1206"+"0"*14,
                DCSYSTEM_ID="0153"+"0"*10, HVDCPOLESYS_ID="0151"+"0"*10)])
    result = model_relations(table, page)
    assert result["relation_gaps"][0]["observed_type"] == "0153"
    assert [r["relation"] for r in result["object_relations"]] == ["pole_system"]
    facts = project_directory_facts("query_national_model_records", {"table": table}, result,
                                    bus=SimpleNamespace(fingerprint="test"))
    assert [r["field"] for r in facts["objects"][0]["relations"]] == ["HVDCPOLESYS_ID"]


def test_method_rejects_neighbor_objects_before_access():
    import pytest
    from epri_national_dispatch_bus.measurements import NationalMeasurements, metric_match_basis
    from epri_national_dispatch_bus.source import BridgeError
    for method, prefix, length, expected in [
        ("AclineDevMeasure", "1210", 18, None),
        ("TransformerWindDevMeasure", "1311", 18, None),
        ("ConverterConMeasure", "0113", 14, None),
        ("HvdcsysConMeasure", "0153", 14, None),
        ("GeneratorDevMeasure", "0111", 14, "PlantConMeasure"),
        ("PwrgridConMeasure", "0401", 18, "SectionConMeasure"),
    ]:
        with pytest.raises(BridgeError) as exc:
            NationalMeasurements._assert_object_ids_match_method(method, ["opaque", prefix.ljust(length,"0")])
        assert exc.value.public_details["expected_method"] == expected
    assert metric_match_basis("TransformerWindDevMeasure", "SG_DEV_TRANSFMWD_B", "1311") is None


def test_ranked_alias_cannot_override_a_conflicting_requested_scope():
    bus = SimpleNamespace(directory_catalog=lambda: object())
    model = dict(rows=[dict(NAME="示例网", ID="grid")], codes=[{}], reported_count=1)
    candidate = dict(MEAS_ID="fixture", NAME_CHN="含低压分布式口径光伏有功功率",
                     object_code="0101", score=42, verified_binding_count=9)
    with patch("epri_national_dispatch_bus.data_atlas.search_atlas_metrics", return_value=[candidate]):
        result = resolve_business_query(bus, "光伏出力", object_name="示例网", preloaded_model=model,
                                        business_scope="调度口径", start_time="2026-01-01T00:00:00+08:00",
                                        end_time="2026-01-01T01:00:00+08:00")
    assert result["state"] == "needs_metric_disambiguation"
    assert "matching_business_scope" in result["missing_inputs"]
    assert "metric" not in result and not result["next_actions"]
    assert result["atlas_metric_candidates"] == [candidate]


def test_history_cannot_decide_between_identically_named_metrics():
    bus = SimpleNamespace(directory_catalog=lambda: object())
    candidates = [dict(MEAS_ID=str(i), NAME_CHN="同名有功功率", object_code="0101",
                       TABLE_NAME_ENG="", score=score) for i, score in enumerate([28, 20])]
    model = dict(rows=[dict(NAME="甲网", ID="grid")], codes=[{}], reported_count=1)
    with patch("epri_national_dispatch_bus.data_atlas.search_atlas_metrics", return_value=candidates):
        result = resolve_business_query(bus, "同名有功功率", object_name="甲网", preloaded_model=model,
                                        start_time="2026-01-01T00:00:00+08:00",
                                        end_time="2026-01-01T01:00:00+08:00")
    assert result["state"] == "needs_metric_disambiguation"
    assert "metric" not in result and not result["next_actions"]
