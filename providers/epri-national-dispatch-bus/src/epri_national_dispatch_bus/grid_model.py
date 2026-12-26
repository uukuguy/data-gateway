"""National node-breaker model. Keep terminal identity, raw codes and source units."""
from collections import defaultdict
import hashlib
import json
import re

from .history_records import original_rows
from .operations import literal
from .source import query_sql, BridgeError

VERSION = "national-grid-model/1"
NODE = "SG_CON_PWRGRID_P_NODE"
TOPO = "SG_CON_PWRGRID_R_TOPO"
PORTS = "FIRST_NODE_ID SECOND_NODE_ID THIRD_NODE_ID FOURTH_NODE_ID FIFTH_NODE_ID".split()
TOPOLOGIES = {"general": TOPO, "sg": TOPO + "_SG", "multiport": TOPO + "_MULTIPORT"}
STATION = "ST_ID VOLTAGE_TYPE ON_TIME OFF_TIME"
LINE = "START_ST_ID END_ST_ID VOLTAGE_TYPE LENGTH RUNNING_STATE ON_TIME OFF_TIME"
# Table, attributes, expected number of terminals (0 = container).
FAMILIES = {
    "grid": ("SG_CON_PWRGRID_B", "PARENT_ID LEVEL", 0),
    "plant": ("SG_CON_PLANT_B", "CONNECTIVE_PG_ID MAX_VOLTAGE_TYPE OPERATE_STATE", 0),
    "substation": ("SG_CON_SUBSTATION_B", "PG_ID TOP_AC_VOLTAGE_TYPE OPERATE_STATE", 0),
    "line": ("SG_DEV_ACLINE_B", LINE + " GRID_ID", 2),
    "dc_line": ("SG_DEV_DCLINE_B", LINE + " DCSYSTEM_ID", 2),
    "transformer": ("SG_DEV_PWRTRANSFM_B", STATION + " MVA_RATE WINDING_N RUNNING_STATE", None),
    "generator": ("SG_DEV_GENERATOR_B", STATION + " MVA_RATE RATED_POWER TERMINAL_VOLTAGE RUNNING_STATE", 1),
    "load": ("SG_CON_LOAD_B", STATION, 1),
    "busbar": ("SG_DEV_BUSBAR_B", STATION + " BAY_ID RUNNING_STATE", 1),
    "breaker": ("SG_DEV_BREAKER_B", STATION + " NORMAL_STATE RUNNING_STATE", 2),
    "disconnector": ("SG_DEV_DIS_B", STATION + " NORMAL_STATE RUNNING_STATE", 2),
    "ground_disconnector": ("SG_DEV_GROUNDDIS_B", STATION + " NORMAL_STATE RUNNING_STATE", 1),
    "capacitor": ("SG_DEV_SHUNTCAPACITOR_B", STATION + " CAPACITY_RATE V_RATE X1", 1),
    "reactor": ("SG_DEV_SHUNTREACTOR_B", STATION + " CAPACITY_RATE V_RATE X1 X0", 1),
}
CHILDREN = {
    "line": ("SG_DEV_ACLINEEND_B", "LINE_ID", "ST_ID"),
    "dc_line": ("SG_DEV_DCLINEEND_B", "LINE_ID", "ST_ID"),
    "transformer": ("SG_DEV_TRANSFMWD_B", "TRANSFM_ID",
                    "ST_ID VOLTAGE_TYPE WIND_TYPE WIRE MVA_RATE V_RATE R X R0 X0 TAP_H TAP_L TAP_N TAP_C V_TAP_N"),
}
TESTS = ("CONNECTION_GROUP NUMBER_OF_WINDINGS VOLTAGE_RATIO NOLOAD_CURRENT NOLOAD_LOSS_KW "
         "SHORT_CIR_IMPED_B SHORT_CIR_IMPED_C SHORT_CIR_IMPED_D")
PARAMETERS = {
    "line": {"SG_DEV_ACLINE_P": "R X B C_UF IMAXLONG IMAX R0 X0 B0 C0_UF R_D R_R X_D X_R"},
    "dc_line": {"SG_DEV_DCLINE_P": "R X L AMPRATING"},
    "generator": {"SG_DEV_GENERATOR_P": "P_MAX P_MIN Q_MAX Q_MIN PF XD0 XD2"},
    "transformer": {
        "SG_DEV_PWRTRANSFM_P": "G B G0 B0 PAR_SIDE",
        "SG_DEV_PWRTRANSFM_P_EXTEND": TESTS + " SHORT_CIR_IMPED_A SHORT_CIR_LOSS_A_KW",
        "SG_DEV_PWRTRANSFM_P_THRWINDING": TESTS + " SHORT_CIR_LOSS_B_KW SHORT_CIR_LOSS_C_KW SHORT_CIR_LOSS_D_KW",
    },
}
BLOCKERS = ["scope_and_boundary_unverified", "source_transaction_unverified", "units_and_bases_unverified",
            "switch_positions_and_taps_unverified", "injections_and_slack_unverified"]


def projections():
    result = {table: "ID NAME " + fields for table, fields, _ in FAMILIES.values()}
    for table, key, fields in CHILDREN.values():
        result[table] = f"ID {key} {fields}"
    for group in PARAMETERS.values():
        for table, fields in group.items():
            result[table] = "ID " + fields
    result[NODE] = "ID TYPE"
    for table in TOPOLOGIES.values():
        result[table] = "ID " + " ".join(PORTS[:2] if table == TOPO else PORTS)
    return {table: fields.split() for table, fields in result.items()}


COLUMNS = projections()


def manifest(catalog):
    """Check the active Atlas generation without refreshing or guessing availability."""
    missing = {}
    with catalog.db() as db:
        db.execute("BEGIN")
        generation = db.execute("SELECT active FROM targets WHERE key='dictionary:fields'").fetchone()
        if generation and generation[0]:
            for table, fields in COLUMNS.items():
                declared = {r[0] for r in db.execute("""
                    SELECT json_extract(payload,'$.attributes.PROPERTY_NAME_ENG') FROM records
                    WHERE target='dictionary:fields' AND generation=?
                    AND json_extract(payload,'$.attributes.TABLE_NAME_ENG')=?""", (generation[0], table))}
                if set(fields) - declared:
                    missing[table] = sorted(set(fields) - declared)
    return dict(schema=VERSION, atlas_fields_generation=generation[0] if generation else None,
                missing_declarations=missing if generation and generation[0] else None,
                families={k: dict(table=t, terminal_table=CHILDREN[k][0] if k in CHILDREN else t if n else None,
                                  parameter_tables=list(PARAMETERS.get(k, {})))
                          for k, (t, _, n) in FAMILIES.items()},
                topology_tables=TOPOLOGIES, node_table=NODE, power_flow_ready=False, blockers=BLOCKERS,
                scope="目录只证明字段声明。逐类按 next_page 读取，跨页按原码合并，禁止混用拓扑表。")


def fetch(bus, table, key, ids, page, size, station_id=None):
    columns = COLUMNS[table]
    sql = f"SELECT {','.join(columns)} FROM SG_DB:{table}"
    if station_id:
        fields = ["ST_ID"] if "ST_ID" in columns else ["START_ST_ID", "END_ST_ID"]
        sql += " WHERE " + " OR ".join(f"{field}={literal(station_id)}" for field in fields)
    elif ids:
        sql += f" WHERE {key} IN ({','.join(map(literal, ids))})"
    result = query_sql(bus.call, table, columns, sql + " ORDER BY ID", page_index=page,
                       page_size=size, timeout_seconds=10, query_class="model_detail")
    return list(original_rows(result)), result["reported_count"]


def valid(value):
    return value is not None and str(value).strip("0 ") != ""


def group(rows, key="ID"):
    index = defaultdict(list)
    for row in rows:
        index[str(row.get(key))].append(row)
    return index


def build_page(read, family, topology, ids, page, size, station_id=None):
    table, _, arity = FAMILIES[family]
    link_table = TOPOLOGIES[topology]
    evidence = {}

    def select(name, keys=None, field="ID", root=False):
        keys = sorted(set(keys or []))
        if not keys and not root:
            return []
        if len(keys) > 100:
            raise ValueError("关联键超限，请减小模型页大小")
        rows, count = read(name, field, keys, page if root else 1, size if root else 200)
        if (not root or keys) and count != len(rows):
            raise ValueError("关联页不完整，禁止截断组装，请缩小范围")
        if any(not valid(r.get("ID")) or (keys and str(r.get(field)) not in keys) for r in rows):
            raise ValueError("模型返回缺少原码或超出请求范围")
        evidence[name] = dict(rows=len(rows), reported_count=count)
        return rows

    roots = select(table, ids, root=True)
    if station_id and any(station_id not in {str(r.get(k)) for k in ("ST_ID", "START_ST_ID", "END_ST_ID")}
                          for r in roots):
        raise ValueError("源返回设备超出厂站范围")
    by_id = group(roots)
    if len(by_id) != len(roots):
        raise ValueError("模型主键重复，不能唯一绑定")
    missing_ids = sorted(set(ids) - by_id.keys())
    if family in CHILDREN:
        child, key, _ = CHILDREN[family]
        children = group(select(child, by_id, key), key)
    else:
        children = by_id if arity else {}
    parameters = {name: group(select(name, by_id)) for name in PARAMETERS.get(family, {})}
    terminals = [str(r["ID"]) for rows in children.values() for r in rows]
    if len(set(terminals)) != len(terminals):
        raise ValueError("端子原码重复，不能唯一绑定")
    links = group(select(link_table, terminals))
    ports = {key: [str(row[p]) for p in PORTS if valid(row.get(p))]
             for key, rows in links.items() if len(rows) == 1 for row in rows}
    nodes = group(select(NODE, [n for values in ports.values() for n in values]))
    elements = []
    for identifier, (source,) in by_id.items():
        issues, connections, ends = [], [], children.get(identifier, [])
        if family in ("line", "dc_line"):
            stations = [str(source.get(k)) for k in ("START_ST_ID", "END_ST_ID")]
            if (not all(valid(source.get(k)) for k in ("START_ST_ID", "END_ST_ID"))
                    or len(set(stations)) != 2 or sorted(str(e.get("ST_ID")) for e in ends) != sorted(stations)):
                issues.append("line_station_mismatch")
            else:
                ends = sorted(ends, key=lambda e: stations.index(str(e["ST_ID"])))
        if family == "transformer":
            if len(ends) not in (2, 3) or any(str(e.get("ST_ID")) != str(source.get("ST_ID")) for e in ends):
                issues.append("winding_set_unverified")
        for end in ends:
            tid = str(end["ID"])
            values = ports.get(tid, [])
            if len(links.get(tid, [])) != 1 or len(values) != (1 if family in CHILDREN else arity):
                issues.append("terminal_binding_unresolved")
            if any(len(nodes.get(n, [])) != 1 for n in values):
                issues.append("node_not_unique_or_missing")
            connections.append(dict(terminal=end if family in CHILDREN else {"ID": tid},
                                    links=links.get(tid, []), node_ids=values))
        ordered = [n for c in connections for n in c["node_ids"]]
        if len(set(ordered)) != len(ordered):
            issues.append("repeated_node")
        params = {name: index.get(identifier, []) for name, index in parameters.items()}
        gaps = []
        if any(len(rows) > 1 for rows in params.values()):
            gaps.append("multiple_parameter_rows")
        if params and not any(params.values()):
            gaps.append("no_parameter_row")
        if family == "line":
            for field in ("R", "X", "C_UF", "IMAXLONG"):
                if not any(r.get(field) not in (None, "") for r in params["SG_DEV_ACLINE_P"]):
                    gaps.append(field)
        if family == "transformer":
            expected = {2: "SG_DEV_PWRTRANSFM_P_EXTEND", 3: "SG_DEV_PWRTRANSFM_P_THRWINDING"}.get(len(ends))
            if not expected or len(params.get(expected, [])) != 1:
                gaps.append("transformer_test_row_unresolved")
            for field in ("MVA_RATE", "V_RATE", "R", "X", "WIND_TYPE"):
                if any(e.get(field) in (None, "") for e in ends):
                    gaps.append("winding." + field)
        boundary = []
        if station_id and family in ("line", "dc_line"):
            boundary = [s for s in stations if s != station_id and s not in ("None", "")]
        elements.append(dict(id=identifier, source=source, terminals=connections, parameters=params,
                             external_station_ids=boundary,
                             node_ids=ordered if not issues else [], connection_gaps=sorted(set(issues)),
                             parameter_gaps=gaps))
    count = evidence[table]["reported_count"]
    result = dict(schema=VERSION, family=family, table=table, topology_table=link_table, station_id=station_id,
                  terminal_table=CHILDREN[family][0] if family in CHILDREN else table if arity else None,
                  node_table=NODE, nodes=dict(nodes), elements=elements, missing_ids=missing_ids,
                  reads=evidence, page_index=page, reported_count=count,
                  next_page=page + 1 if not ids and page * size < count else None,
                  power_flow_ready=False, blockers=BLOCKERS)
    result["page_digest"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    if missing_ids or any(e["connection_gaps"] or e["parameter_gaps"] for e in elements):
        result["gaps"] = [dict(reason="grid_model_incomplete", message="部分原码、端子、节点或参数缺失或不唯一，见逐件缺口。")]
    return result


def grid_model(bus, family=None, topology="general", equipment_ids=None, page_index=1, page_size=10, station_id=None):
    if station_id is not None and (equipment_ids is not None or family not in FAMILIES
            or FAMILIES[family][2] == 0 or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", station_id)):
        raise ValueError("厂站限定仅适用于设备类别且不可同时指定设备原码")
    if family is None:
        if equipment_ids is not None or page_index != 1:
            raise ValueError("请指定设备类别")
        return manifest(bus.directory_catalog())
    if family not in FAMILIES or topology not in TOPOLOGIES or not 1 <= page_size <= 20 or not 1 <= page_index <= 1000000:
        raise ValueError("模型类别、拓扑或分页无效")
    if equipment_ids is not None and (page_index != 1 or not 1 <= len(equipment_ids) <= page_size
            or len(set(equipment_ids)) != len(equipment_ids)
            or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v) for v in equipment_ids)):
        raise ValueError("按原码查询必须为第一页，原码唯一且不超过页大小")
    if hasattr(bus, "archive"):
        raise BridgeError("offline_grid_model_not_captured")
    catalog = bus.directory_catalog()
    atlas = manifest(catalog)
    missing = atlas["missing_declarations"]
    checked = {}

    def read(table, *args):
        if missing is None or table in missing:
            # A cold/incomplete index is not evidence that a source table is absent.
            columns = ["PROPERTY_NAME_ENG"]
            sql = ("SELECT PROPERTY_NAME_ENG FROM SG_DB:SG_META_PROPERTY WHERE TABLE_NAME_ENG="
                   + literal(table) + " AND PROPERTY_NAME_ENG IN ("
                   + ",".join(map(literal, COLUMNS[table])) + ")")
            fields = query_sql(bus.call, "SG_META_PROPERTY", columns, sql, page_size=200)
            if set(COLUMNS[table]) - {r.get("PROPERTY_NAME_ENG") for r in fields["rows"]}:
                raise BridgeError("source_fields_not_declared")
            checked[table] = "source_dictionary"
        else:
            checked[table] = "atlas"

        return fetch(bus, table, *args, station_id=station_id if table == FAMILIES[family][0] else None)

    result = build_page(read, family, topology, equipment_ids or [], page_index, page_size, station_id)
    result.update(atlas_fields_generation=atlas["atlas_fields_generation"], field_evidence=checked)
    if result["next_page"]:
        result["next_actions"] = [dict(tool="get_national_grid_model", purpose="同范围继续下一页",
            arguments=dict(family=family, topology=topology, station_id=station_id,
                           page_index=result["next_page"], page_size=page_size))]
    return result
