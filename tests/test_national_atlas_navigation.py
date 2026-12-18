from types import SimpleNamespace
from unittest.mock import patch

from epri_national_dispatch_bus.business_navigation import resolve_business_query


def test_verified_single_source_offers_direct_prepare():
    point = {"candidates": [{"data_source_id": "source-1"}]}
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
