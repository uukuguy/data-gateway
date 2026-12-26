from epri_national_dispatch_bus.measurements import NationalMeasurements


def test_prepared_default_does_not_probe_source(tmp_path):
    def unexpected_call(*args, **kwargs):
        raise AssertionError("Prepared metadata must resolve locally")

    service = NationalMeasurements(
        unexpected_call, tmp_path, "national",
        metric_defaults={"version": "test-v1", "entries": [{
            "method": "PwrgridConMeasure", "key": "grid.load",
            "aliases": ["省网负荷"], "metric_id": "123", "name": "测试负荷",
        }]},
    )
    result = service.discover(method="PwrgridConMeasure", business_metric="省网负荷")
    assert result["metric_default"]["metric_id"] == "123"
    assert result["metric_defaults_version"] == "test-v1"

    prepared = service.prepare(
        "PwrgridConMeasure", ["grid1"], "123", "source1",
        "2026-06-01T00:00:00+08:00", "2026-06-01T01:00:00+08:00",
    )
    assert prepared["metric_defaults_version"] == "test-v1"
    assert prepared["metric_definitions"][0]["NAME_CHN"] == "测试负荷"
    assert service.discover(
        method="GeneratorDevMeasure", business_metric="省网负荷"
    )["metric_default_status"] == "unconfigured"


def test_resolve_business_query_uses_metric_defaults_v9_and_preserves_explicit_scope(tmp_path):
    import json
    from pathlib import Path
    from epri_national_dispatch_bus.operations import NationalBus
    from epri_national_dispatch_bus.business_navigation import resolve_business_query

    root = Path(__file__).resolve().parents[1]
    example = json.loads((root / "config/providers/epri-national-dispatch-bus.example.json").read_text())
    defaults = example["tool_connections"]["epri-national-dispatch-bus"]["metric_defaults"]
    assert defaults["version"] == "national-metric-defaults-example-v9"
    assert len(defaults["entries"]) >= 34

    calls = []

    def fake_call(request, timeout):
        calls.append(request)
        params = request["params"]
        if request["method"] == "getDataList":
            table = params.get("tableName")
            if table == "SG_CON_PWRGRID_B":
                vals = [{"ID": {"code": "0101330000", "value": "0101330000"}, "NAME": {"value": "浙江电网"}}]
                return {"success": True, "body": json.dumps({"code": "200", "data": {"count": 1, "values": vals}})}
            if table == "SG_CON_PLANT_B":
                vals = [{"ID": {"code": "01111500000006", "value": "01111500000006"}, "NAME": {"value": "呼和浩特抽水蓄能电站"}}]
                return {"success": True, "body": json.dumps({"code": "200", "data": {"count": 1, "values": vals}})}
        if request["method"] == "getDataListBySQL" and "SG_SYS_MEAS_B" in params.get("sql", ""):
            vals = [
                {"MEAS_ID": {"value": "11032001"}, "NAME_CHN": {"value": "电网发受有功"}, "TABLE_NAME_ENG": {"value": "SG_CON_PWRGRID_B"}},
                {"MEAS_ID": {"value": "21032001"}, "NAME_CHN": {"value": "全口径发受电力"}, "TABLE_NAME_ENG": {"value": "SG_CON_PWRGRID_B"}},
            ]
            return {"success": True, "body": json.dumps({"code": "200", "data": {"count": 2, "values": vals}})}
        raise AssertionError(f"Unexpected call: {request}")

    token_file = tmp_path / "national.token"
    token_file.write_text("fixture-token")
    bus = NationalBus({
        "url": "http://fixture",
        "token_file": str(token_file),
        "state_path": str(tmp_path / "state"),
        "source_fingerprint": "fixture",
        "metric_defaults": defaults,
    }, call=fake_call)

    r_default = resolve_business_query(
        bus, "省网负荷", object_type="电网", object_name="浙江电网",
        start_time="2026-06-15T00:00:00+08:00", end_time="2026-06-15T01:00:00+08:00",
    )
    assert r_default["state"] == "ready_for_binding_lookup"
    assert r_default["metric_read_from"] == "metric_defaults"
    assert r_default["metric_defaults_version"] == "national-metric-defaults-example-v9"
    assert r_default["metric"]["MEAS_ID"] == "11032001"
    assert {c["metric_id"] for c in r_default["metric_default_candidates"]} == {"11032001", "21032001"}
    assert r_default["next_actions"][0]["tool"] == "discover_national_measurements"
    assert not any("SG_SYS_MEAS_B" in c.get("params", {}).get("sql", "") for c in calls)

    r_scoped = resolve_business_query(
        bus, "省网负荷", object_type="电网", object_name="浙江电网",
        start_time="2026-06-15T00:00:00+08:00", end_time="2026-06-15T01:00:00+08:00",
        business_scope="全社会口径",
    )
    assert r_scoped["metric_read_from"] == "source"
    assert "metric" not in r_scoped and not r_scoped["next_actions"]  # 全口径不能替代全社会
    assert any("SG_SYS_MEAS_B" in c.get("params", {}).get("sql", "") for c in calls)

    r_plant = resolve_business_query(
        bus, "电厂发电有功功率", object_type="电厂", object_name="呼和浩特抽水蓄能电站",
        start_time="2026-06-15T00:00:00+08:00", end_time="2026-06-15T01:00:00+08:00",
    )
    assert r_plant["metric"]["MEAS_ID"] == "30022001"
    assert r_plant["state"] == "ready_for_binding_lookup"

    r_pump = resolve_business_query(
        bus, "抽水功率", object_type="电厂", object_name="呼和浩特抽水蓄能电站",
        start_time="2026-06-15T01:00:00+08:00", end_time="2026-06-15T04:00:00+08:00",
    )
    assert [c["metric_id"] for c in r_pump["metric_default_candidates"]] == ["42192001", "30022001"]
    assert bus.measurements().resolve_default_metric("HvdcsysConMeasure", "直流输送能力")[0]["metric_id"] == "00002005"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "含低压分布式口径光伏有功功率")[0]["metric_id"] == "51112001"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "风电")[0]["metric_id"] == "16012001"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "光伏")[0]["metric_id"] == "13062001"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "调度口径负荷")[0]["metric_id"] == "11032001"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "全口径负荷")[0]["metric_id"] == "21032001"
    assert bus.measurements().resolve_default_metric("PwrgridConMeasure", "全口径光伏")[0]["metric_id"] == "23062001"

    from epri_national_dispatch_bus.business_navigation import resolve_business_queries
    bus_batch = NationalBus({
        "url": "http://fixture",
        "token_file": str(token_file),
        "state_path": str(tmp_path / "state-batch"),
        "source_fingerprint": "fixture",
        "metric_defaults": defaults,
    }, call=fake_call)
    before_calls = len(calls)
    bundle = resolve_business_queries(
        bus_batch, ["风电", "光伏", "含低压分布式光伏"], object_type="电网", object_name="浙江电网",
        start_time="2026-06-15T00:00:00+08:00", end_time="2026-06-15T01:00:00+08:00",
    )
    new_calls = calls[before_calls:]
    assert sum(1 for c in new_calls if c.get("method") == "getDataList" and c["params"].get("tableName") == "SG_CON_PWRGRID_B") == 1
    assert not any("SG_SYS_MEAS_B" in c.get("params", {}).get("sql", "") for c in new_calls)
    assert bundle["summary"] == {"total": 3, "ready_for_binding_lookup": 3, "unresolved": 0}
    assert len(bundle["next_actions"]) == 1
    assert bundle["next_actions"][0]["tool"] == "discover_national_measurements"
    assert bundle["next_actions"][0]["arguments"]["metric_ids"] == ["16012001", "13062001", "51112001"]


def test_active_catalog_overrides_legacy_generator_default(tmp_path):
    import json
    from epri_national_dispatch_bus.directory_catalog import normalized
    from epri_national_dispatch_bus.operations import NationalBus

    legacy = dict(method="GeneratorDevMeasure", key="pump", name="抽水功率", metric_id="13302001")
    bus = NationalBus(dict(url="http://fixture", state_path=str(tmp_path), source_fingerprint="test",
                           metric_defaults=dict(version="legacy", entries=[legacy])),
                      call=lambda *_: None)
    cat = bus.directory_catalog()
    row = normalized("metrics", dict(OBJ_ID="0101", TABLE_NAME_ENG="SG_DEV_GENERATOR_B",
                                     MEAS_ID="13302001", NAME_CHN="调度口径抽蓄抽水有功功率"), {})
    with cat.db() as db:
        db.execute("INSERT INTO targets(key,active,updated) VALUES('dictionary:metrics','a',?)", (cat.clock(),))
        db.execute("INSERT INTO records VALUES('dictionary:metrics','a','1',?)", (json.dumps(row),))
    svc = bus.measurements()
    assert not svc.resolve_default_metric("GeneratorDevMeasure", "pump")
    assert not svc._lookup_metric_definition("GeneratorDevMeasure", "13302001")["rows"]
    assert svc._lookup_metric_definition("PwrgridConMeasure", "13302001")["catalog_table_mismatch"]


def test_legacy_grid_aliases_cannot_change_scope(tmp_path):
    service = NationalMeasurements(
        lambda *_: None, tmp_path, "test",
        metric_defaults={"version": "legacy", "entries": [
            dict(method="PwrgridConMeasure", key="load", name="全口径发受电力",
                 aliases=["全口径负荷", "全社会负荷"], metric_id="21032001"),
            dict(method="PwrgridConMeasure", key="solar", name="含低压分布式口径光伏有功功率",
                 aliases=["全口径光伏", "含低压分布式光伏"], metric_id="51112001"),
        ]},
    )
    for name in ("全社会负荷", "全口径光伏"):
        assert service.resolve_default_metric("PwrgridConMeasure", name) == []
    for name in ("全口径负荷", "含低压分布式光伏"):
        assert len(service.resolve_default_metric("PwrgridConMeasure", name)) == 1


def test_full_scoped_name_only_reuses_one_exact_registration(tmp_path):
    from epri_national_dispatch_bus.business_navigation import resolve_business_query
    from epri_national_dispatch_bus.operations import NationalBus

    name = "含低压分布式口径光伏有功功率"
    def definition(code, label=name):
        return dict(method="PwrgridConMeasure", key="solar." + code, aliases=[name], name=label, metric_id=code)

    for index, (entries, cold_hit) in enumerate([
        ([definition("51112001")], True),
        ([definition("51112001", name + "参考值")], False),
        ([definition("51112001"), definition("51112002")], False),
        ([definition("51112001", "全口径光伏有功功率")], False),
    ]):
        calls = []
        def search(*args, **kwargs):
            calls.append(args)
            return {"rows": [], "codes": [], "reported_count": 0, "next_page": None}
        bus = NationalBus(dict(url="http://fixture", state_path=str(tmp_path / str(index)),
                               metric_defaults={"version": "fixture", "entries": entries}),
                          call=lambda *_: (_ for _ in ()).throw(AssertionError("transport")))
        bus.search_directory = search
        resolution = resolve_business_query(bus, name)
        assert len(calls) == int(not cold_hit)
        assert bool(resolution.get("metric")) is cold_hit
        assert not resolution.get("data_coverage_verified") and not resolution["next_actions"]
        if cold_hit:
            assert resolution["metric"]["MEAS_ID"] == "51112001"
            assert resolution["metric_read_from"] == "metric_defaults"
            assert resolution["requested_scope"] == "含低压分布式口径"
            # A current catalog supersedes a registered alias even on a name miss.
            with bus.directory_catalog().db() as db:
                db.execute("INSERT INTO targets(key,active,updated) VALUES('dictionary:metrics','new',0)")
            assert "metric" not in resolve_business_query(bus, name)
            assert len(calls) == 1
