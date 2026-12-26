"""Grid-scoped, content-addressed study cases from a single national Atlas."""
import base64
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from .topology import active_models, records
from .source import BridgeError, query_sql
from .operations import literal
from .grid_model import BLOCKERS, fetch, group

GRID = "SG_CON_PWRGRID_B"
LINE = "SG_DEV_ACLINE_B"
STATIONS = {"SG_CON_PLANT_B": "CONNECTIVE_PG_ID", "SG_CON_SUBSTATION_B": "PG_ID",
            "SG_CON_CONVERSUBSTATION_B": "PG_ID", "SG_CON_ES_B": "CONNECTIVE_PG_ID"}
VERSION = "national-grid-case/1"
FORMATS = {"pandapower": "json", "pypsa": "nc"}


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def scope_ids(grids, root, descendants):
    children = defaultdict(list)
    for key, row in grids.items():
        children[row.get("PARENT_ID")].append(key)
    result, queue = {root}, [root]
    while descendants and queue:
        for child in children[queue.pop()]:
            if child in result:
                raise ValueError("Grid parent cycle")
            result.add(child)
            queue.append(child)
    return result


def select_case(catalog, grid, descendants, min_kv, boundary):
    with catalog.db() as db:
        db.execute("BEGIN")
        versions = active_models(catalog, db, [GRID, *STATIONS, LINE])
        if not versions:
            raise BridgeError("national_case_atlas_incomplete")
        grids = {r["ID"]: r for r in records(db, versions, GRID)}
        matches = [r for key, r in grids.items() if key == grid or r["NAME"] == grid]
        if len(matches) != 1:
            return dict(candidates=matches[:20], total_candidates=len(matches),
                        gaps=[dict(reason="grid_not_unique", message="请用电网原码或完整唯一名称选择算例。")])
        root = matches[0]["ID"]
        members = scope_ids(grids, root, descendants)
        stations = {}
        for table, field in STATIONS.items():
            for row in records(db, versions, table):
                if row["ID"] in stations:
                    raise ValueError("Ambiguous station identity")
                stations[row["ID"]] = (table, row.get(field))
        local = {key for key, (_, owner) in stations.items() if owner in members}
        buses, lines, excluded = {}, [], Counter()
        for payload, in db.execute("SELECT payload FROM records WHERE target=? AND generation=?",
                                   ("model:" + LINE, versions[LINE])):
            item = json.loads(payload)
            raw, display = item["source_codes"], item["attributes"]
            a, b = (raw.get(k) for k in ("START_ST_ID", "END_ST_ID"))
            if a not in local and b not in local:
                continue
            if display.get("RUNNING_STATE") != "在运":
                excluded["not_in_service_or_unknown"] += 1
                continue
            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*kV", str(display.get("VOLTAGE_TYPE")), re.I)
            if not match:
                excluded["unknown_voltage"] += 1
                continue
            kv = float(match[1])
            if kv < min_kv:
                excluded["below_min_kv"] += 1
                continue
            if a == b or any(s not in stations or stations[s][1] not in grids for s in (a, b)):
                excluded["unresolved_or_same_station"] += 1
                continue
            external = a not in local or b not in local
            if external and boundary == "internal":
                excluded["boundary"] += 1
                continue
            ends = []
            for station in (a, b):
                key = f"{station}@{kv:g}kV"
                buses[key] = dict(id=key, vn_kv=kv, station_id=station, station_table=stations[station][0],
                                  voltage_code=str(raw.get("VOLTAGE_TYPE") or ""),
                                  grid_id=stations[station][1], external=station not in local)
                ends.append(key)
            lines.append(dict(id=str(raw.get("ID") or item["object_id"]), from_node=ends[0],
                              to_node=ends[1], boundary=external, source={},
                              voltage_code=raw.get("VOLTAGE_TYPE"), running_code=raw.get("RUNNING_STATE")))
    if len({r["id"] for r in lines}) != len(lines):
        raise ValueError("Duplicate line ID")
    return dict(scope=dict(id=root, name=matches[0]["NAME"], grid_count=len(members), station_count=len(local)),
                selection=dict(descendants=descendants, minimum_kv=float(min_kv), boundary=boundary,
                               representation="ac_station_voltage", membership="connected_grid"),
                source_snapshot=versions, buses=sorted(buses.values(), key=lambda b: b["id"]),
                lines=sorted(lines, key=lambda r: r["id"]), excluded=dict(excluded))


def enrich(bus, case):
    """Resolve exact line IDs, never silently accept a different Atlas generation's stations."""
    if hasattr(bus, "archive"):
        raise BridgeError("offline_grid_model_not_captured")
    lines = case["lines"]
    if len(lines) > 500:
        raise BridgeError("national_case_parameter_budget")
    for start in range(0, len(lines), 100):
        batch = lines[start:start+100]
        ids = [line["id"] for line in batch]
        tables = []
        for name in (LINE, "SG_DEV_ACLINE_P"):
            rows, count = fetch(bus, name, "ID", ids, 1, 200)
            index = group(rows)
            if count != len(rows) or set(index) - set(ids) or any(len(v) != 1 for v in index.values()):
                raise ValueError("Line parameter binding ambiguous")
            tables.append(index)
        for line in batch:
            identifier = line["id"]
            src = tables[0].get(identifier, [{}])[0]
            if any(src.get(field) != line[end].split("@")[0] for field, end in
                   (("START_ST_ID", "from_node"), ("END_ST_ID", "to_node"))):
                raise BridgeError("national_case_source_changed")
            if any(str(src.get(k)) != str(line[f]) for k, f in
                   (("VOLTAGE_TYPE", "voltage_code"), ("RUNNING_STATE", "running_code"))):
                raise BridgeError("national_case_source_changed")
            line.update(source=src, electrical_parameters=tables[1].get(identifier, [{}])[0])


def flow_settings(bus, grid_id):
    table = "SG_CON_PWRGRID_P_POWERFLOW"
    fields = "PG_ID BAL_MACHINE EPS_P EPS_Q EPS_VLT EPS_PHS PF_CALC_TYPE ITMAX_NR ITMAX_PQ FLAT_START UNBAL_TYPE".split()
    sql = f"SELECT {','.join(fields)} FROM SG_DB:{table} WHERE PG_ID={literal(grid_id)}"
    page = query_sql(bus.call, table, fields, sql, page_size=200)
    from .history_records import original_rows
    rows = list(original_rows(page))
    if page["next_page"] or any(row.get("PG_ID") != grid_id for row in rows):
        raise ValueError("Unexpected power-flow settings scope")
    return rows


def case_directory(bus):
    return bus.root / "national-observations" / digest(bus.fingerprint)


def read_case(bus, artifact, offset=0, length=65536):
    if not re.fullmatch(r"[0-9a-f]{64}", artifact) or offset < 0 or not 1 <= length <= 196608:
        raise ValueError("Invalid national case artifact")
    path = case_directory(bus) / artifact
    if not path.is_file() or offset >= path.stat().st_size:
        raise ValueError("Missing case artifact or invalid offset")
    if path.stat().st_mtime + 86400 <= time.time():
        raise BridgeError("model_artifact_expired")
    with path.open("rb") as file:
        file.seek(offset)
        chunk = file.read(length)
        end = file.tell()
    return dict(artifact=artifact, offset=offset, total_bytes=path.stat().st_size, bytes=len(chunk), content_base64=base64.b64encode(chunk).decode(),
                next_offset=end if end < path.stat().st_size else None, sha256=artifact)


def publish(directory, path):
    with path.open("rb") as file:
        key = hashlib.file_digest(file, "sha256").hexdigest()
    size = path.stat().st_size
    os.replace(path, directory / key)
    return dict(artifact=key, sha256=key, bytes=size, filename=path.name)


def compile_study(bus, case, engine, scenario, case_id):
    from data_gateway.network_model_demo import prepare_demo, load_profile
    from data_gateway.network_model_export import export_model
    from data_gateway.model_engines import engine_version
    from data_gateway.network_model_parameters import convert_parameters
    engine_version(engine)
    profile_path = Path(__file__).resolve().parents[4] / "config/business/model-demo.json"
    if not profile_path.is_file():
        profile_path = Path("/etc/data-gateway/business/model-demo.json")
    profile = load_profile(profile_path)
    source = dict(case, source_records=case.get("transformer_records", dict(equipment={}, topology=[])), adapter_version=VERSION,
                  quality=dict(blocking_reasons=BLOCKERS))
    from data_gateway.model_scenario import normalize_scenario
    params = convert_parameters(source, normalize_scenario(scenario), frequency_hz=profile["frequency_hz"])
    model = prepare_demo(source, profile, scenario=scenario, parameters=params)
    revision = digest([case_id, model["profile_sha256"], model["scenario"], model["lines"], model["transformers"]])
    artifact_ref = digest([revision, engine, engine_version(engine)])
    model.update(source_instance=bus.fingerprint, artifact_ref=artifact_ref, national_case=case,
                 source_records=source["source_records"],
                 baseline=dict(model_ref="national:" + case_id, model_revision=revision),
                 station_buses={b["id"]: b for b in case["buses"]})
    model["quality"].update(representation="assumed_ac_station_voltage", case_id=case_id,
                            model_revision=revision, source_parameters_verified=False)
    directory = case_directory(bus)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in directory.iterdir():
        if re.fullmatch(r"[0-9a-f]{64}", old.name) and old.is_file():
            try:
                if old.stat().st_mtime < time.time() - 86400:
                    old.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        summary, archive = export_model(model, engine, temp)
        native = Path(temp) / summary["model_file"]
        bundle = publish(directory, archive)
        metadata = dict(**summary, artifact_ref=artifact_ref, sha256=bundle["sha256"], bytes=bundle["bytes"],
                        package_format="zip", expires_at=time.time() + 86390,
                        transport=dict(tool="read_national_grid_case", encoding="base64", max_chunk_bytes=196608))
        report = Path(temp) / "case.json"
        report.write_text(json.dumps(dict(case=case, summary=summary, assumptions=model["assumptions"],
                                          scenario=model["scenario"], islands=model["islands"]),
                                     ensure_ascii=False, allow_nan=False))
        return dict(model_revision=revision, artifact_ref=artifact_ref, bundle=bundle, metadata=metadata,
                    native=publish(directory, native),
                    evidence=publish(directory, report), element_map=publish(directory, Path(temp)/"element-map.json"),
                    engine=engine, engine_version=summary["engine_version"], counts=summary["loaded_counts"],
                    island_count=len(model["islands"]), demo_only=True, operating_case_verified=False)


def grid_case(bus, grid, descendants=True, minimum_kv=220, boundary="internal", purpose="inspect",
              enrich_from_bus=False, expected_case_id=None,
              history_at=None, max_age_minutes=0, *, with_bundle=False, case_kind="topology", engine=None):
    from .grid_series import alias, resolve
    from . import ah4
    if alias(grid) in ah4.PINS:
        if (case_kind not in ("topology", "station_equivalent") or purpose not in ("open", "inspect") or engine not in (None,"pandapower")
                or not descendants or minimum_kv != 220 or boundary != "internal" or enrich_from_bus or max_age_minutes):
            raise ValueError("站级算例仅支持固定范围的 pandapower 等值实验")
        return ah4.open_case(bus,expected_case_id,history_at,purpose=="inspect",with_bundle,alias(grid))
    if code := alias(grid):
        from .grid_products import catalog
        selected = resolve(catalog(bus), code, expected_case_id, history_at)
        if case_kind not in ("topology", selected["kind"]):
            raise BridgeError("national_case_source_changed")
        grid, case_kind, expected_case_id = selected["grid"], selected["kind"], selected["case_id"]
    if case_kind != "topology":
        from .grid_products import KINDS, open_product
        if (case_kind not in KINDS or not expected_case_id or purpose not in ("open","inspect")
                or not descendants or minimum_kv != 220 or boundary != "internal" or enrich_from_bus or max_age_minutes):
            raise ValueError("实验需按目录中的原始范围和算例 ID 打开")
        return open_product(bus,grid,case_kind,expected_case_id,history_at,engine,with_bundle,purpose=="inspect")
    if engine not in (None, "pandapower"):
        raise ValueError("当前拓扑仅支持 pandapower")
    if (history_at is not None and purpose != "operating") or (max_age_minutes and not history_at):
        raise ValueError("历史分析需要 operating 和 history_at")
    if purpose not in ("open","inspect","operating"):
        raise ValueError("只允许使用国调真实数据")
    case = select_case(bus.directory_catalog(), grid, descendants, minimum_kv, boundary)
    if "gaps" in case:
        return case
    if enrich_from_bus:
        enrich(bus, case)
        station_transformers(bus, case)
        case["power_flow_settings"] = flow_settings(bus, case["scope"]["id"])
    case_id = digest([VERSION, bus.fingerprint, case])
    if expected_case_id and expected_case_id != case_id:
        raise BridgeError("national_case_source_changed")
    tx = case.get("transformer_records", {})
    result = dict(schema=VERSION, transformer_count=len(tx.get("equipment", {}).get("transformers", [])),
                  excluded_winding_sets=len(tx.get("excluded_winding_sets", [])), case_id=case_id, scope=case["scope"], selection=case["selection"],
                  buses=len(case["buses"]), lines=len(case["lines"]), excluded=case["excluded"],
                  boundary_lines=sum(r["boundary"] for r in case["lines"]),
                  parameter_rows=sum(bool(r.get("electrical_parameters")) for r in case["lines"]),
                  power_flow_settings=case.get("power_flow_settings"), real_power_flow_ready=False,
                  blockers=BLOCKERS, model_scope="厂站电压层仅用于筛选。补参时按绕组原码核对主变节点，不推定站内导通、开关状态或运行注入。")
    if purpose == "operating" or not case["lines"]:
        result["gaps"] = [dict(reason="operating_case_unverified" if case["lines"] else "no_selected_lines",
                               message="缺少已核实的运行断面或所选范围无可用交流线路，未生成求解文件。")]
        if purpose == "operating" and case["lines"]:
            from .case_library import observations
            evidence = observations(bus, case_id, case["scope"]["id"], case_directory(bus))
            if history_at is not None:
                from .grid_history import historical_context
                result["history"] = historical_context(
                    bus, case["scope"]["id"], history_at, max_age_minutes,
                    case_directory(bus) / evidence["artifact"] if evidence else None)
                if evidence:
                    evidence["reference_time"] = evidence.pop("grid_observation")["time"]
            if evidence:
                result.update(observations=evidence, parameter_rows=evidence["counts"]["parameter_rows"],
                              transformer_count=evidence["counts"]["transformers"],
                              model_scope="同范围国调原始资料。电网总量仅供对照，不能代替节点注入。开关、分接头、边界和同刻断面未核实。")
    elif purpose == "open":
        from .case_library import observations
        directory=case_directory(bus)
        proof=observations(bus,case_id,case["scope"]["id"],directory)
        if not proof:
            result["gaps"]=[dict(reason="observations_not_captured",message="没有对应的同源观测资料。未生成网络。")]
            return result
        from data_gateway.national_grid import from_observations
        import pandapower as pp
        net=from_observations(directory/proof["artifact"],proof["sha256"],case_id,case["scope"]["id"],bus.fingerprint)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            path=Path(tmp)/"topology.pandapower.json"
            pp.to_json(net,path)
            topology=publish(directory,path)
        if with_bundle:
            from .grid_artifact import package
            result.update(package(bus, net, topology))
        result.update(topology=topology, observations=proof, model_scope=net.gateway_quality["scope"],
                      buses=len(net.bus),lines=len(net.line),excluded_lines=net.gateway_quality["excluded_lines"],
                      parameter_rows=proof["counts"]["parameter_rows"],transformer_count=0,
                      source_transformers=len(net.source_transformers), source_windings=len(net.source_windings),
                      windings_with_unique_node=net.gateway_quality["windings_with_unique_node"],
                      equivalent_pq_candidates=len(net.equivalent_pq_candidates),
                      demo_only=False,capabilities=["observed_generator_pq","observed_winding_taps","line_topology","observed_pq","source_transformers",
                                                   "source_windings","source_transformer_tests","equivalent_pq_candidates"])
    return result


def list_cases(bus, page_index=1, page_size=20, parent_id=None, verified_only=False, case_kind="topology", grid=None, history_at=None):
    from .grid_products import catalog as products, listing, available
    from .grid_series import alias, RELEASE
    from . import ah4
    if alias(grid) in ah4.PINS or case_kind == "station_equivalent":
        if case_kind not in ("topology","station_equivalent") or verified_only or parent_id is not None:
            raise ValueError("站级算例仅支持按系列号查询等值实验")
        return ah4.listing(bus,history_at,page_index,page_size, grid is None or alias(grid) in ah4.PINS, alias(grid) if alias(grid) in ah4.PINS else None)
    if (code := alias(grid)) and case_kind == "topology":
        if code not in RELEASE:
            raise BridgeError("national_case_source_changed")
        case_kind = "branch" if code.startswith("SGAI-L") else "section"
    if case_kind != "topology":
        if parent_id is not None or verified_only:
            raise ValueError("实验不能按已验收或父级目录查询")
        return listing(products(bus),case_kind,grid,history_at,page_index,page_size)
    if grid is not None or history_at is not None:
        raise ValueError("按名称和历史分钟筛选需要 branch 或 section")
    if verified_only:
        if parent_id is not None:
            raise ValueError("Parent filter only applies to the Atlas candidate list")
        return dict(schema="national-grid-library/1",demo_only=False,grids=[],next_page=None,total=0,
                    readiness="尚无通过真实历史潮流验收的完整算例。可按名称打开真实线路端拓扑。")
    catalog = bus.directory_catalog()
    with catalog.db() as db:
        db.execute("BEGIN")
        versions = active_models(catalog, db, [GRID])
        if not versions:
            raise BridgeError("national_case_atlas_incomplete")
        candidates = [dict(grid_id=row["ID"], name=row["NAME"], parent_id=row.get("PARENT_ID"),
                           level=row.get("LEVEL")) for row in records(db, versions, GRID)
                      if parent_id is None or row.get("PARENT_ID") == parent_id]
    candidates.sort(key=lambda item: (str(item["level"]), item["grid_id"]))
    end = page_index * page_size
    mounted = []
    if getattr(bus, "observation_library_path", None):
        from .case_library import observation_catalog
        by_id = {r["grid_id"]:r for r in candidates}
        for row in observation_catalog(bus)["cases"]:
            candidate = by_id.get(row["grid_id"])
            if candidate and row.get("level") == "省级" and row["name"] == candidate["name"]:
                mounted.append(dict(grid_id=row["grid_id"], name=row["name"], case_id=row["case_id"], level="省级",
                                    observation_time=row["observation_time"], real_power_flow_ready=False))
    overview = available(products(bus))
    for series in ah4.PINS:
        if ah4.archive(bus, series):
            overview["series"]["codes"].append(series)
        overview["counts"]["station_equivalent"] = 60
    return dict(schema=VERSION, products=overview, mounted_provinces=mounted, grids=candidates[end-page_size:end], total=len(candidates),
                next_page=page_index + 1 if end < len(candidates) else None, engines=["pandapower"],
                readiness="候选电网。选定后用 get_national_grid_case 检查范围和算例条件。")


def station_transformers(bus, case):
    """Use station layers only for selection. Resolve winding nodes in the primary topology."""
    from .grid_model import PARAMETERS, NODE, TOPO, PORTS, valid

    lookup = defaultdict(dict)
    for b in case["buses"]:
        if not b["external"] and b.get("voltage_code"):
            lookup[b["station_id"]][b["voltage_code"]] = b["id"]
    stations = sorted(key for key, values in lookup.items() if len(values) >= 2)
    if len(stations) > 100:
        raise BridgeError("national_case_transformer_budget")

    def bounded(table, key, ids, batch_size=100):
        rows = []
        for start in range(0, len(ids), batch_size):
            batch = ids[start:start + batch_size]
            page, count = fetch(bus, table, key, batch, 1, 200)
            if count != len(page) or len(rows) + count > 1200:
                raise BridgeError("national_case_transformer_budget")
            if any(str(row.get(key)) not in batch or not row.get("ID") for row in page):
                raise BridgeError("national_case_source_changed")
            rows.extend(page)
        if len(group(rows)) != len(rows):
            raise BridgeError("national_case_source_changed")
        return rows

    parents = bounded("SG_DEV_PWRTRANSFM_B", "ST_ID", stations, 20)
    # State codes are observed on each selected line alongside its Atlas display value.
    running = {str(line["running_code"]) for line in case["lines"] if line.get("running_code")}
    parents = [r for r in parents if len(running) == 1 and str(r.get("RUNNING_STATE")) in running]
    if len(parents) > 200:
        raise BridgeError("national_case_transformer_budget")
    windings = group(bounded("SG_DEV_TRANSFMWD_B", "TRANSFM_ID",
                             [r["ID"] for r in parents], 40), "TRANSFM_ID")
    selected, terminals, connections, excluded = [], [], [], []
    winding_ids = [str(w["ID"]) for parts in windings.values() for w in parts]
    links = group(bounded(TOPO, "ID", winding_ids))
    ports = {key: [str(rows[0][p]) for p in PORTS if valid(rows[0].get(p))]
             for key, rows in links.items()}
    node_ids = sorted({values[0] for values in ports.values() if len(values) == 1})
    nodes = group(bounded(NODE, "ID", node_ids))
    for parent in parents:
        parts = windings.get(str(parent["ID"]), [])
        station = parent["ST_ID"]
        inside = {str(w.get("VOLTAGE_TYPE")) for w in parts} & set(lookup[station])
        ends = [ports.get(str(w["ID"]), []) for w in parts]
        if (len(parts) not in (2, 3) or len(inside) < 2
                or any(w.get("ST_ID") != station for w in parts)
                or any(len(values) != 1 or values[0] not in nodes for values in ends)
                or len({values[0] for values in ends}) != len(parts)):
            excluded.append(parent["ID"])
            continue
        selected.append(parent)
        terminals.extend(parts)
        connections.extend(links[str(w["ID"])][0] for w in parts)
    ids = [row["ID"] for row in selected]
    case["transformer_records"] = dict(
        equipment=dict(transformers=selected, windings=terminals), topology=connections,
        parameters={t: bounded(t, "ID", ids) for t in PARAMETERS["transformer"]},
        excluded_winding_sets=excluded, candidate_stations=len(stations))
