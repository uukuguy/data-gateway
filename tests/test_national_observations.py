import hashlib
import json
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest

from epri_national_dispatch_bus.case_library import observations
from epri_national_dispatch_bus.source import BridgeError
from scripts.build_national_observations import assess, LINE, PARAM, ENDS, TOPO, NODE, SCHEMA
from scripts.national_case_snapshot import common, INDICATORS, SOURCE, ZONE


def test_last_common_minute_preserves_zero_and_rejects_nonfinite():
    start = datetime(2026, 12, 21, 18, tzinfo=ZONE)
    rows = [
        dict(
            ID=g,
            MEAS_TYPE=m,
            CREATE_TIME=int(start.timestamp() * 1000),
            DATASOURCE_ID=SOURCE,
            V00=0,
            V01="9",
            V02="10",
            V03=11,
        )
        for g in ("a", "b")
        for m in INDICATORS
    ]
    rows[-1].update(V01="", V02="nan")
    cutoff = start.replace(minute=2)
    assert common(rows, {"a", "b"}, start, cutoff)["slot"] == "V00"
    assert common(rows, {"a", "b"}, start, cutoff, earliest=cutoff) is None
    assert common(rows[:-1], {"a", "b"}, start, cutoff) is None
    with pytest.raises(ValueError):
        common(rows + rows[:1], {"a", "b"}, start, cutoff)
    rows[0]["DATASOURCE_ID"] = "different"
    with pytest.raises(ValueError):
        common(rows, {"a", "b"}, start, cutoff)


def test_changed_line_and_missing_data_remain_visible():
    line = dict(id="1", from_node="x", to_node="y", voltage_code="k", running_code="yes")
    tables = {
        LINE: {"1": [dict(START_ST_ID="a", END_ST_ID="c", VOLTAGE_TYPE="k", RUNNING_STATE="no")]},
        PARAM: {"1": [dict(R=0, X="", B=1, IMAXLONG=5)]},
        ENDS: {},
        TOPO: {},
        NODE: {},
    }
    result = assess(line, {"x": "a", "y": "b"}, tables)
    assert set(result["gaps"]) == {
        "station_changed",
        "RUNNING_STATE_changed",
        "X_missing",
        "C_UF_missing",
        "ends_unverified",
    }
    assert result["parameters"] == tables[PARAM]["1"]


def test_observations_bound_to_atlas_grid_and_content(tmp_path):
    bus = SimpleNamespace(archive=True, fingerprint="atlas", observation_library_path=tmp_path)
    info = dict(
        schema=SCHEMA,
        real_power_flow_ready=False,
        atlas_fingerprint="atlas",
        grid_id="g",
        case_id="c",
        blockers=["no_load"],
        counts={},
        line_gaps={},
        grid_observation={},
    )
    temp = tmp_path / "partial"
    with zipfile.ZipFile(temp, "w") as f:
        f.writestr("manifest.json", json.dumps(info))
    key = hashlib.sha256(temp.read_bytes()).hexdigest()
    path = temp.rename(tmp_path / (key + ".zip"))
    (tmp_path / "catalog.json").write_text(
        json.dumps(
            dict(
                schema=SCHEMA,
                real_power_flow_ready=False,
                atlas_fingerprint="atlas",
                cases=[dict(grid_id="g", case_id="c", sha256=key)],
            )
        )
    )
    store = tmp_path / "store"
    assert observations(bus, "other", "g", store) is None
    result = observations(bus, "c", "g", store)
    assert not result["real_power_flow_ready"] and (store / key).read_bytes() == path.read_bytes()
    path.write_bytes(b"changed")
    with pytest.raises(BridgeError, match="invalid"):
        observations(bus, "c", "g", store)
    bus.fingerprint = "other"
    with pytest.raises(BridgeError, match="source_changed"):
        observations(bus, "c", "g", store)


def test_historical_window_uses_only_prior_values_and_bounds_age():
    from epri_national_dispatch_bus.grid_history import summarize, window

    now = datetime(2026, 12, 21, 10, tzinfo=ZONE)
    hour = datetime(2026, 12, 20, 23, tzinfo=ZONE)
    row = dict(
        ID="g",
        MEAS_TYPE=INDICATORS[0],
        DATASOURCE_ID=SOURCE,
        CREATE_TIME=int(hour.timestamp() * 1000),
        V59=0,
        V58=5,
    )
    later = dict(row, CREATE_TIME=int(hour.timestamp() * 1000) + 3600000, V02=99)
    args = window("2026-12-21T00:01:00+08:00", 2, now)
    result = summarize("g", [row, later], *args)["metrics"]
    assert result[INDICATORS[0]]["age_minutes"] == 2
    assert result[INDICATORS[0]]["value"] == 0
    assert result[INDICATORS[1]]["value"] is None
    strict = window("2026-12-21T00:01:00+08:00", 0, now)
    assert summarize("g", [row, later], *strict)["metrics"][INDICATORS[0]]["value"] is None
    day = summarize("g", [row], *window("2026-12-20", 0, now))["metrics"][INDICATORS[0]]
    assert day["missing_minutes"] == 1438 and day["observed_mean"] == 2.5
    with pytest.raises(ValueError):
        window("2026-12-21", 0, now)
    with pytest.raises(ValueError):
        window("2026-12-20T10:00", 0, now)
    with pytest.raises(ValueError):
        window("2026-12-20", 5, now)


def test_signed_equivalent_never_combines_sources_or_fills_missing_values():
    from epri_national_dispatch_bus.operating_inputs import signed_pairs, PQ

    instant = datetime(2026, 12, 20, 12, 3, tzinfo=ZONE)
    hour = int(instant.replace(minute=0).timestamp() * 1000)
    members = [dict(DEV_ID="1312A", OBJ_TYPE="1312", SYMBOL=1), dict(DEV_ID="1210B", OBJ_TYPE="1210", SYMBOL=-1)]

    def pair(source, values):
        return [dict(CREATE_TIME=hour, DATASOURCE_ID=source, MEAS_TYPE=key, V03=v) for key, v in zip(PQ, values)]

    rows = {"1312A": pair("a", [0, 2]), "1210B": pair("b", [3, 4])}
    assert not signed_pairs(members, rows, instant)["signed_sums"]
    rows["1210B"] += pair("a", [3, 4])
    result = signed_pairs(members, rows, instant)
    assert not result["injection_verified"]
    assert result["signed_sums"] == [dict(source="a", values={"00002001": -3, "00002002": -2})]
    rows["1312A"][0]["V03"] = ""
    assert not signed_pairs(members, rows, instant)["signed_sums"]
    rows["1312A"] = pair("a", [1, 2]) * 2
    assert not signed_pairs(members, rows, instant)["signed_sums"]
    members[0]["SYMBOL"] = ""
    assert "unknown_sign" in signed_pairs(members, rows, instant)["gaps"]


def test_switch_as_of_prohibits_lookahead_and_ambiguous_status():
    from epri_national_dispatch_bus.operating_inputs import switch_history

    t = datetime(2026, 12, 20, 12, tzinfo=ZONE)
    row = dict(ID="breaker", TIME=int(t.timestamp() * 1000), DATASOURCE_ID="a", STATUS_VALUE=1001)
    later = dict(row, TIME=row["TIME"] + 1, STATUS_VALUE=1002)
    (result,) = switch_history([later, row], t)
    assert result["last_code"] == 1001 and result["changes"] == 1
    (result,) = switch_history([row, dict(row, STATUS_VALUE=1002)], t)
    assert result["ambiguous"] and result["last_code"] is None
    assert len(switch_history([row, dict(row, DATASOURCE_ID="b")], t)) == 2


def test_paired_line_preserves_orientation_and_rejects_cross_source():
    from epri_national_dispatch_bus.operating_inputs import paired_ends, PQ

    t = datetime(2026, 12, 20, 23, tzinfo=ZONE)
    line = dict(
        atlas={"id": "l"},
        base=[dict(START_ST_ID="s", END_ST_ID="t")],
        gaps=[],
        terminals=[{"end": {"ST_ID": "t", "ID": "e2"}}, {"end": {"ST_ID": "s", "ID": "e1"}}],
    )
    samples = {
        k: dict(
            rows=[
                dict(ACLINEEND_ID=k, DATASOURCE_ID="a", MEAS_TYPE=m, CREATE_TIME=int(t.timestamp() * 1000), V00=v)
                for m, v in zip(PQ, values)
            ]
        )
        for k, values in [("e1", (10, 0)), ("e2", (-9, -1))]
    }
    (pair,) = paired_ends(line, samples, t)
    assert [r["id"] for r in pair["ends"]] == ["e1", "e2"]
    samples["e1"]["rows"][0]["DATASOURCE_ID"] = "b"
    assert not paired_ends(line, samples, t)


def test_transformer_test_requires_matching_windings_and_complete_test():
    from scripts.build_national_observations import WD, PARAMETERS, transformer_evidence

    base = dict(ID="x", ST_ID="a")
    wd = [
        dict(ID=n, ST_ID="a", TRANSFM_ID="x", WIND_TYPE=n, R=0, X=1, MVA_RATE=10, V_RATE=110) for n in ("1", "2")
    ]
    tables = {t: {} for t in PARAMETERS["transformer"]}
    tables[WD] = {"x": wd}
    requested = {t: {"x"} for t in tables}
    test = "SG_DEV_PWRTRANSFM_P_EXTEND"
    assert transformer_evidence(base, tables, requested)["gaps"] == ["test_not_unique_or_missing"]
    tables[test]["x"] = [dict(SHORT_CIR_IMPED_A=10, SHORT_CIR_LOSS_A_KW=4)]
    assert not transformer_evidence(base, tables, requested)["gaps"]
    wd[0]["V_RATE"] = ""
    assert "V_RATE_missing" in transformer_evidence(base, tables, requested)["gaps"]
    wd[0]["ST_ID"] = "b"
    assert "winding_set_unverified" in transformer_evidence(base, tables, requested)["gaps"]


def test_winding_connection_requires_unique_primary_link_and_node():
    from scripts.build_national_observations import winding_connection
    from data_gateway.national_grid import _transformer_tables

    part = dict(ID="w", TRANSFM_ID="t", ST_ID="s", VOLTAGE_TYPE="v")
    link = dict(ID="w", FIRST_NODE_ID="0", SECOND_NODE_ID="n")
    topology = {TOPO: ({"w": [link]}, set()), NODE: ({"n": [{"ID": "n"}]}, set())}
    assert winding_connection(part, topology)["gap"] == "topology_not_queried"
    topology[TOPO][1].add("w")
    assert winding_connection(part, topology)["gap"] == "node_not_queried"
    topology[NODE][1].add("n")
    connection = winding_connection(part, topology)
    assert connection["node_id"] == "n"
    row = dict(base=dict(ID="t", ST_ID="s"), gaps=[], windings=[part], parameters={}, connections=[connection])
    frame = _transformer_tables([row], {})["source_windings"]
    assert frame.node_id.tolist() == ["n"] and not frame.in_station_layer.any()
    link["FIRST_NODE_ID"] = "other"
    assert winding_connection(part, topology)["gap"] == "port_not_unique"
    with pytest.raises(ValueError, match="Unverified winding node"):
        _transformer_tables([row], {})
    topology[TOPO][0]["w"].append(link)
    assert winding_connection(part, topology)["gap"] == "link_not_unique"


def test_equivalent_candidates_preserve_zero_and_reject_wrong_time_or_gaps():
    from data_gateway.national_grid import _equivalent_candidates

    stamp = "2026-12-20T23:59:00+08:00"
    row = dict(base=dict(ID="e", ST_ID="s", VOLTAGE_TYPE="v"), components=[{}], gaps=[],
               injection_verified=False, time=stamp,
               signed_sums=[dict(source="x", values={"00002001": 0, "00002002": -2})])
    table = _equivalent_candidates([row, dict(row, time="other"), dict(row, gaps=["meter_not_queried"])], stamp)
    assert table.p_raw.tolist() == [0] and table.q_raw.tolist() == [-2]
    assert table.source.tolist() == ["x"]


def test_open_grid_rejects_demo_library(tmp_path):
    from data_gateway.national_grid import open_grid

    (tmp_path / "catalog.json").write_text(json.dumps(dict(schema=SCHEMA, demo_only=True, cases=[],
                                                          atlas_fingerprint="atlas")))
    with pytest.raises(ValueError, match="国调原始观测"):
        open_grid("G", tmp_path)


def test_case_library_on_live_gateway_checks_both_identities(tmp_path):
    from epri_national_dispatch_bus.case_library import observation_catalog

    bus = SimpleNamespace(archive=tmp_path, observation_library_path=tmp_path,
                          fingerprint="atlas", expected_source="original")
    doc = dict(schema=SCHEMA, atlas_fingerprint="atlas", real_power_flow_ready=False, cases=[])
    path = tmp_path / "catalog.json"
    for change in ({}, dict(source_fingerprint="other"),
                   dict(source_fingerprint="original", atlas_fingerprint="other")):
        path.write_text(json.dumps({**doc, **change}))
        with pytest.raises(BridgeError, match="national_case_source_changed"):
            observation_catalog(bus)
    path.write_text(json.dumps(dict(doc, source_fingerprint="original")))
    assert observation_catalog(bus)["cases"] == []


def test_device_point_requires_unique_same_source_and_minute(monkeypatch, tmp_path):
    from scripts import national_device_point as device

    monkeypatch.setattr(device, "ROOT", tmp_path)
    monkeypatch.setattr(device, "generators", lambda: [("g","s"), ("other","elsewhere")])
    point = dict(time="2026-12-20T23:59:00+08:00", slot="V59", source="origin")
    hour = int(datetime.fromisoformat(point["time"]).replace(minute=0).timestamp()*1000)
    for base, key in ((device.GEN,"g"), (device.WD,"w")):
        folder, table, cols, extra = device.plan(point, base)
        (folder/table).mkdir(parents=True)
        rows = [dict(ID=key, DATASOURCE_ID="a", MEAS_TYPE=m, CREATE_TIME=hour, V59=0)
                for m in device.METRICS[base]]
        rows += [dict(rows[0], DATASOURCE_ID="b")] * 2
        doc = dict(table=table, job_id=base, retrieved=point["time"], columns=cols, source="origin",
                   filters=[dict(field="ID",op="in",value=[key]), *extra], rows=rows)
        path = folder/table/"batch.json"
        path.write_text(json.dumps(doc))
    select = device.load_points(point, {})
    counts, records = select({"s"}, [dict(windings=[dict(ID="w")])])
    assert counts["generator_inventory"] == counts["generators_with_pq"] == counts["windings_with_tap"] == 1
    assert not select({"elsewhere"}, [])[1]["generators"]
    for samples in records.values():
        assert list(samples[0]["values"].values())[0] == 0 and "values" not in samples[1]
    doc["rows"][0]["CREATE_TIME"] += 3600000
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="row mismatch"):
        device.load_points(point, {})
