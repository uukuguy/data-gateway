import base64
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from epri_national_dispatch_bus import grid_case as case
from epri_national_dispatch_bus import grid_model as model
from epri_national_dispatch_bus.source import BridgeError
from scripts.national_grid_package import initialize, save_page


def source():
    return {
        case.LINE: [dict(ID="L", START_ST_ID="A", END_ST_ID="B")],
        "SG_DEV_ACLINEEND_B": [dict(ID="e2", LINE_ID="L", ST_ID="B"), dict(ID="e1", LINE_ID="L", ST_ID="A")],
        "SG_DEV_ACLINE_P": [dict(ID="L", R=0, X=1, C_UF=0, IMAXLONG=200)],
        model.TOPO: [dict(ID="e1", FIRST_NODE_ID="N1", SECOND_NODE_ID="000"),
                     dict(ID="e2", FIRST_NODE_ID="N2")],
        model.NODE: [dict(ID="N1"), dict(ID="N2")],
    }


def build(tables, family="line", station=None):
    def read(table, key, ids, page, size):
        rows = [r for r in tables.get(table, []) if not ids or r[key] in ids]
        return rows, len(rows)
    return model.build_page(read, family, "general", [], 1, 10, station)


def test_terminal_orientation_and_parameter_identity():
    page = build(source(), station="A")
    line, = page["elements"]
    assert line["node_ids"] == ["N1", "N2"]
    assert line["external_station_ids"] == ["B"]
    assert not line["parameter_gaps"] and not page["power_flow_ready"]
    assert line["parameters"]["SG_DEV_ACLINE_P"][0]["R"] == 0
    assert build(source(), station="A")["page_digest"] == page["page_digest"]


@pytest.mark.parametrize("broken", ["zero", "extra", "duplicate", "wrong_station", "missing_node", "short"])
def test_unverified_links_never_produce_edges(broken):
    tables = source()
    if broken == "zero":
        tables[model.TOPO][0]["FIRST_NODE_ID"] = "00000"
    if broken == "extra":
        tables[model.TOPO][0]["SECOND_NODE_ID"] = "N2"
    if broken == "duplicate":
        tables[model.TOPO].append(tables[model.TOPO][0])
    if broken == "wrong_station":
        tables["SG_DEV_ACLINEEND_B"][0]["ST_ID"] = "A"
    if broken == "missing_node":
        tables[model.NODE].pop()
    if broken == "short":
        tables[model.TOPO][0]["FIRST_NODE_ID"] = "N2"
    item = build(tables)["elements"][0]
    assert item["connection_gaps"] and item["node_ids"] == []


def test_windings_and_independent_test_tables():
    tables = {"SG_DEV_PWRTRANSFM_B": [dict(ID="T", ST_ID="S")],
              "SG_DEV_TRANSFMWD_B": [dict(ID=f"w{i}", TRANSFM_ID="T", ST_ID="S", WIND_TYPE=i,
                                          V_RATE=10, MVA_RATE=5, R=1, X=2) for i in range(3)],
              model.TOPO: [dict(ID=f"w{i}", FIRST_NODE_ID=f"n{i}") for i in range(3)],
              model.NODE: [dict(ID=f"n{i}") for i in range(3)],
              "SG_DEV_PWRTRANSFM_P_THRWINDING": [dict(ID="T", SHORT_CIR_IMPED_B=5)]}
    transformer, = build(tables, "transformer")["elements"]
    assert transformer["node_ids"] == ["n0", "n1", "n2"]
    assert transformer["parameters"]["SG_DEV_PWRTRANSFM_P_EXTEND"] == []
    assert transformer["parameters"]["SG_DEV_PWRTRANSFM_P_THRWINDING"][0]["SHORT_CIR_IMPED_B"] == 5


def test_out_of_scope_or_truncated_stops():
    tables = source()
    with pytest.raises(ValueError):
        build(tables, station="unknown")
    with pytest.raises(ValueError):
        model.build_page(lambda *a: (source()[case.LINE], 2), "line", "general", ["L"], 1, 1)
    with pytest.raises(ValueError):
        model.grid_model(None, family="line", station_id="' OR 1=1")
    with pytest.raises(BridgeError, match="offline_grid_model_not_captured"):
        model.grid_model(SimpleNamespace(archive=True), family="line")


def test_scope_parent_cycle():
    grids = {"a": {}, "b": {"PARENT_ID": "a"}, "c": {"PARENT_ID": "b"}}
    assert case.scope_ids(grids, "a", True) == set(grids)
    assert case.scope_ids(grids, "a", False) == {"a"}
    grids["a"]["PARENT_ID"] = "c"
    with pytest.raises(ValueError):
        case.scope_ids(grids, "a", True)


def catalog(tmp_path):
    path = tmp_path / "atlas"
    tables = {case.GRID: [dict(ID="G", NAME="电网"), dict(ID="H", PARENT_ID="G", NAME="下级"),
                          dict(ID="X", NAME="外网")],
              "SG_CON_PLANT_B": [dict(ID="A", CONNECTIVE_PG_ID="G")],
              "SG_CON_SUBSTATION_B": [dict(ID="B", PG_ID="H"), dict(ID="C", PG_ID="X", DCC_ID="G")],
              case.LINE: [dict(ID=key, START_ST_ID="A", END_ST_ID=end, RUNNING_STATE=state, VOLTAGE_TYPE=kv)
                          for key, end, state, kv in [("L", "B", "在运", "500kV"), ("O", "C", "在运", "500kV"),
                                                      ("R", "B", "退运", "500kV"), ("D", "B", "在运", "35kV")]]}
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE targets(key,active,updated); CREATE TABLE records(target,generation,payload);")
        for table in [case.GRID, *case.STATIONS, case.LINE]:
            db.execute("INSERT INTO targets VALUES (?,?,?)", ("model:" + table, "v1", 1))
            for row in tables.get(table, []):
                db.execute("INSERT INTO records VALUES (?,?,?)", ("model:" + table, "v1",
                           json.dumps(dict(source_codes=row, attributes=row))))
        db.commit()
    return SimpleNamespace(clock=lambda: 2, interval=lambda k: 10, db=lambda: closing(sqlite3.connect(path)))


def test_grid_case_and_operating_gate(tmp_path):
    cat = catalog(tmp_path)
    bus = SimpleNamespace(directory_catalog=lambda: cat, fingerprint="demo", root=tmp_path)
    assert case.list_cases(bus, parent_id="G")["grids"][0]["grid_id"] == "H"
    checked = case.grid_case(bus, "电网")
    assert checked["lines"] == 1 and checked["buses"] == 2
    assert checked["excluded"] == {"boundary": 1, "not_in_service_or_unknown": 1, "below_min_kv": 1}
    assert case.grid_case(bus, "G", descendants=False)["lines"] == 0
    assert case.grid_case(bus, "G", boundary="include_external")["boundary_lines"] == 1
    assert case.grid_case(bus, "missing")["total_candidates"] == 0
    with pytest.raises(BridgeError, match="source_changed"):
        case.grid_case(bus, "G", minimum_kv=35, expected_case_id=checked["case_id"])
    packet = case.grid_case(bus, "G", purpose="operating")
    assert packet["gaps"] and not packet["real_power_flow_ready"] and "native" not in packet
    with pytest.raises(ValueError):
        case.grid_case(bus, "G", purpose="study")
    assert "topology" not in case.grid_case(bus, "G", purpose="open")
    cat.clock = lambda: 100
    with pytest.raises(BridgeError, match="atlas_incomplete"):
        case.grid_case(bus, "G")


def test_download_scope(tmp_path):
    bus = SimpleNamespace(root=tmp_path, fingerprint="test")
    store = case.case_directory(bus)
    store.mkdir(parents=True)
    path = tmp_path / "native"
    path.write_bytes(b"abcde")
    key = case.publish(store, path)["artifact"]
    page = case.read_case(bus, key, length=2)
    assert base64.b64decode(page["content_base64"]) == b"ab"
    assert case.read_case(bus, key, page["next_offset"])["next_offset"] is None
    for invalid in ("../native", "", key.upper()):
        with pytest.raises(ValueError):
            case.read_case(bus, invalid)
    bus.fingerprint = "another"
    with pytest.raises(ValueError):
        case.read_case(bus, key)


def test_atomic_package(tmp_path):
    page = dict(build(source()), atlas_fields_generation="g1", field_evidence={})
    scope = dict(families=["line"], station_id=None, topology_table=model.TOPO, page_size=10)
    packet = dict(data=page, provenance=dict(provider_id="epri-national-dispatch-bus",
                                            source_instance="s", data_environment="test"))
    with closing(sqlite3.connect(tmp_path / "package")) as db:
        initialize(db)
        save_page(db, packet, scope)
        with pytest.raises(ValueError):
            save_page(db, packet, scope)
        packet["provenance"]["source_instance"] = "another"
        with pytest.raises(ValueError):
            save_page(db, packet, scope)
        assert db.execute("SELECT node FROM terminals ORDER BY port").fetchall() == [("N1",), ("N2",)]


def test_transformer_requires_actual_winding_nodes_including_tertiary(monkeypatch):
    data = dict(selection=dict(minimum_kv=220), lines=[dict(running_code=1003)],
                buses=[dict(station_id="S", external=False, voltage_code=str(code), vn_kv=kv, id=str(kv))
                       for code, kv in [(1003, 500), (1005, 220)]])
    tables = {
        "SG_DEV_PWRTRANSFM_B": [dict(ID="T", ST_ID="S", RUNNING_STATE=1003)],
        "SG_DEV_TRANSFMWD_B": [dict(ID=f"W{v}", TRANSFM_ID="T", ST_ID="S", VOLTAGE_TYPE=v, V_RATE=rate)
                              for v, rate in [(1005, 230), (1007, 66), (1003, 525)]],
        "SG_DEV_PWRTRANSFM_P_THRWINDING": [dict(ID="T", NOLOAD_LOSS_KW=33)],
        model.TOPO: [dict(ID=f"W{v}", FIRST_NODE_ID=f"N{v}") for v in (1005,1007,1003)],
        model.NODE: [dict(ID=f"N{v}") for v in (1005,1007,1003)],
    }

    def fetch(bus, name, key, ids, page, size):
        rows = tables.get(name, [])
        return rows, len(rows)

    monkeypatch.setattr(case, "fetch", fetch)
    case.station_transformers(None, data)
    tx = data["transformer_records"]
    assert [r["FIRST_NODE_ID"] for r in tx["topology"]] == ["N1005", "N1007", "N1003"]
    assert len(data["buses"]) == 2
    assert len(tx["parameters"]["SG_DEV_PWRTRANSFM_P_THRWINDING"]) == 1
    tables[model.NODE].pop(1)
    case.station_transformers(None, data)
    assert data["transformer_records"]["excluded_winding_sets"] == ["T"]
    assert not data["transformer_records"]["topology"]


def test_parameter_refresh_rejects_station_or_state_drift(monkeypatch):
    line = dict(id="L", from_node="A@500kV", to_node="B@500kV", voltage_code=1003, running_code=1003)
    row = dict(ID="L", START_ST_ID="A", END_ST_ID="B", VOLTAGE_TYPE=1003, RUNNING_STATE=1001)
    monkeypatch.setattr(case, "fetch", lambda *args: ([row], 1) if args[1] == case.LINE else ([], 0))
    with pytest.raises(BridgeError, match="source_changed"):
        case.enrich(None, {"lines": [line]})
    row["RUNNING_STATE"] = 1003
    case.enrich(None, {"lines": [line]})
    assert line["electrical_parameters"] == {}


def test_library_guards_and_pagination(tmp_path):
    bus = SimpleNamespace(archive=True, fingerprint="atlas", case_library_path=tmp_path)
    path = tmp_path / "catalog.json"
    rows = [dict(grid_id=str(i), name=str(i), level="省级", case_id=str(i), model_revision="r",
                 buses=3, lines=2, islands=1) for i in (1, 2)]
    doc = dict(schema="national-grid-library/1", demo_only=True, source_fingerprint="atlas", cases=rows)
    path.write_text(json.dumps(doc))
    from epri_national_dispatch_bus.case_library import available
    assert case.list_cases(bus, verified_only=True)["total"] == 0
    page = available(bus, 1, 1)
    assert page["next_page"] == 2 and page["grids"] == [rows[0]]
    assert available(bus, 2, 1)["next_page"] is None
    with pytest.raises(ValueError):
        case.list_cases(bus, verified_only=True, parent_id="1")
    bus.fingerprint = "different"
    with pytest.raises(BridgeError, match="source_changed"):
        available(bus, 1, 1)
    bus.case_library_path = None
    with pytest.raises(BridgeError, match="unavailable"):
        available(bus, 1, 1)


def test_restore_rejects_corrupt_bundle(tmp_path):
    from epri_national_dispatch_bus.case_library import restore
    folder = tmp_path / "1"
    folder.mkdir()
    (folder / "native").write_bytes(b"changed")
    file = dict(filename="native", bytes=7, sha256="0" * 64, artifact="0" * 64)
    entry = dict(case_id="id", engine="pandapower", model_revision="revision", passed=True,
                 native=file, bundle=file, metadata=dict(quality=dict(demo_only=True, real_power_flow_ready=False),
                                                        target_format="pandapower", sha256=file["sha256"]))
    (folder / "pandapower.json").write_text(json.dumps(entry))
    row = dict(grid_id="1", case_id="id", model_revision="revision", status="passed",
               engines={"pandapower": entry})
    (tmp_path / "catalog.json").write_text(json.dumps(dict(schema="national-grid-library/1", demo_only=True,
                                                          source_fingerprint="atlas", cases=[row])))
    bus = SimpleNamespace(archive=True, fingerprint="atlas", case_library_path=tmp_path)
    assert restore(bus, "other", "1", "pandapower", tmp_path / "cache") is None
    with pytest.raises(BridgeError, match="invalid"):
        restore(bus, "id", "1", "pandapower", tmp_path / "cache")
    assert not list((tmp_path / "cache").iterdir())


def test_capstone_transport_is_opt_in():
    from scripts.national_snapshot_contracts import replay_registrations

    def names(enabled):
        return [t["name"] for doc in replay_registrations(model_transport=enabled) for t in doc["tools"]]

    aliases = {"get_network_model_artifact", "read_network_model_artifact"}
    ordinary, enabled = names(False), names(True)
    assert aliases.isdisjoint(ordinary)
    assert set(enabled) == set(ordinary) | aliases
    assert all(enabled.count(name) == 1 for name in aliases)


def test_capstone_transport_binds_source_digest_and_expiry(tmp_path):
    import time
    from epri_national_dispatch_bus.grid_artifact import transport

    bus = SimpleNamespace(root=tmp_path, fingerprint="scope")
    directory = case.case_directory(bus)
    directory.mkdir(parents=True)
    archive = tmp_path / "model.zip"
    archive.write_bytes(b"transport")
    ref = "a" * 64
    doc = dict(case.publish(directory, archive), artifact_ref=ref, expires_at=time.time() + 60, source_gaps=[])
    manifest = directory / (ref + ".artifact.json")
    manifest.write_text(json.dumps(doc))
    assert transport(bus, ref)["gaps"] == []
    chunk = transport(bus, ref, offset=1, length=3, expected_sha256=doc["sha256"])
    assert base64.b64decode(chunk["base64"]) == b"ran"
    with pytest.raises(BridgeError, match="national_case_source_changed"):
        transport(bus, ref, offset=0, expected_sha256="0" * 64)
    with pytest.raises(BridgeError, match="model_artifact_unavailable"):
        transport(SimpleNamespace(root=tmp_path, fingerprint="other"), ref)
    manifest.write_text(json.dumps(dict(doc, expires_at=0)))
    with pytest.raises(BridgeError, match="model_artifact_expired"):
        transport(bus, ref, offset=0)
