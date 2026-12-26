"""Build private evidence packages. No numeric defaults, bus merging or load allocation."""

from collections import Counter, defaultdict
import csv
import hashlib
import json
from math import isfinite
import os
import zipfile

from epri_national_dispatch_bus.grid_case import VERSION, digest
from epri_national_dispatch_bus.grid_model import (
    BLOCKERS,
    COLUMNS,
    PARAMETERS,
    PORTS,
    TOPOLOGIES,
    valid,
)
from .national_case_terminal_samples import samples
from .national_terminal_sources import coverage, provenance
from .national_operating_inputs import load_events, load_equivalents
from .national_case_evidence import (
    ROOT,
    atlas_fingerprint,
    LINE,
    PARAM,
    ENDS,
    TOPO,
    NODE,
    scopes,
)

TX = "SG_DEV_PWRTRANSFM_B"
WD = "SG_DEV_TRANSFMWD_B"
FLOW = "SG_CON_PWRGRID_P_POWERFLOW"
SCHEMA = "national-grid-observations/1"


def number(x):
    try:
        return not isinstance(x, bool) and isfinite(float(x))
    except (ValueError, TypeError):
        return False


def index(table, source, jobs, field="ID", root=ROOT):
    by_key = defaultdict(list)
    requested = set()
    for f in sorted((root / table).glob("*.json")):
        doc = json.loads(f.read_text())
        filters = doc["filters"]
        if table == TX and len(filters) == 1:
            continue
        key = filters[0]
        if (
            doc["source"] != source
            or doc["table"] != table
            or key["field"] != field
            or key["op"] != "in"
            or table in COLUMNS
            and doc["columns"] != COLUMNS[table]
        ):
            raise ValueError("Inconsistent retrieval for " + table)
        ids = set(key["value"])
        if requested & ids:
            raise ValueError("Overlapping query batches for " + table)
        requested.update(ids)
        jobs[doc["job_id"]] = dict(
            table=table,
            retrieved=doc["retrieved"],
            sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
        )
        for r in doc["rows"]:
            if str(r[field]) not in ids:
                raise ValueError("Unrequested row")
            by_key[str(r[field])].append(dict(r, _job=doc["job_id"]))
    return by_key, requested


def assess(line, stations, tables):
    k = line["id"]
    base, params, ends = (tables[t].get(k, []) for t in (LINE, PARAM, ENDS))
    issues = []
    expected = [stations[line[f]] for f in ("from_node", "to_node")]
    if len(base) != 1:
        issues.append("base_not_unique_or_missing")
    else:
        row = base[0]
        if [str(row[f]) for f in ("START_ST_ID", "END_ST_ID")] != expected:
            issues.append("station_changed")
        for f, attr in (
            ("VOLTAGE_TYPE", "voltage_code"),
            ("RUNNING_STATE", "running_code"),
        ):
            if str(row[f]) != str(line[attr]):
                issues.append(f + "_changed")
    if len(params) != 1:
        issues.append("parameter_not_unique_or_missing")
    else:
        for field in ("R", "X", "B", "C_UF", "IMAXLONG"):
            if not number(params[0].get(field)):
                issues.append(field + "_missing")
    if (
        sorted(str(e["ST_ID"]) for e in ends) != sorted(expected)
        or len({e["ID"] for e in ends}) != 2
    ):
        issues.append("ends_unverified")
    terminals = []
    for end in ends:
        links = tables[TOPO].get(str(end["ID"]), [])
        ports = [str(link[p]) for link in links for p in PORTS if valid(link.get(p))]
        nodes = [n for p in ports for n in tables[NODE].get(p, [])]
        if len(links) != 1 or len(ports) != 1 or len(nodes) != 1:
            issues.append("node_unverified")
        terminals.append(dict(end=end, links=links, nodes=nodes))
    if len(terminals) == 2 and terminals[0]["nodes"] == terminals[1]["nodes"]:
        issues.append("node_unverified")
    return dict(
        atlas=line,
        base=base,
        parameters=params,
        terminals=terminals,
        gaps=sorted(set(issues)),
    )


def winding_connection(winding, topology):
    key = str(winding["ID"])
    links, queried = topology[TOPO]
    nodes, checked = topology[NODE]
    rows = links.get(key, [])
    result = dict(winding_id=key, links=rows, nodes=[], node_id=None)
    if key not in queried:
        return dict(result, gap="topology_not_queried")
    if len(rows) != 1 or str(rows[0]["ID"]) != key:
        return dict(result, gap="link_not_unique")
    ports = [str(rows[0][p]) for p in PORTS if valid(rows[0].get(p))]
    if len(ports) != 1:
        result["nodes"] = [r for key in ports for r in nodes.get(key, [])]
        return dict(result, gap="port_not_unique")
    node = ports[0]
    if node not in checked:
        return dict(result, gap="node_not_queried")
    result["nodes"] = nodes.get(node, [])
    if len(result["nodes"]) != 1 or str(result["nodes"][0]["ID"]) != node:
        return dict(result, gap="node_not_unique")
    return dict(result, node_id=node, gap=None)


def transformer_evidence(row, tables, requested, topology=None):
    k = str(row["ID"])
    windings = tables[WD].get(k, [])
    parameters = {t: tables[t].get(k, []) for t in PARAMETERS["transformer"]}
    gaps = []
    if k not in requested[WD]:
        gaps.append("windings_not_queried")
    elif (
        len(windings) not in (2, 3)
        or len({w["ID"] for w in windings}) != len(windings)
        or any(
            w["ST_ID"] != row["ST_ID"] or str(w["TRANSFM_ID"]) != k for w in windings
        )
    ):
        gaps.append("winding_set_unverified")
    else:
        if any(not valid(w["WIND_TYPE"]) for w in windings) or len(
            {w["WIND_TYPE"] for w in windings}
        ) != len(windings):
            gaps.append("winding_roles_unverified")
        for field in ("R", "X", "MVA_RATE", "V_RATE"):
            if any(not number(w[field]) for w in windings):
                gaps.append(field + "_missing")
        expected = (
            "SG_DEV_PWRTRANSFM_P_EXTEND"
            if len(windings) == 2
            else "SG_DEV_PWRTRANSFM_P_THRWINDING"
        )
        if k not in requested[expected]:
            gaps.append("test_not_queried")
        elif len(parameters[expected]) != 1:
            gaps.append("test_not_unique_or_missing")
        else:
            test = parameters[expected][0]
            for suffix in "A" if len(windings) == 2 else "BCD":
                for field in (
                    "SHORT_CIR_IMPED_" + suffix,
                    "SHORT_CIR_LOSS_" + suffix + "_KW",
                ):
                    if not number(test.get(field)):
                        gaps.append(field + "_missing")
    connections = (
        [winding_connection(w, topology) for w in windings]
        if topology is not None
        else []
    )
    return dict(
        base=row,
        windings=windings,
        parameters=parameters,
        gaps=gaps,
        connections=connections,
    )


def build(folder=None):
    os.umask(0o077)
    snapshot = json.loads((ROOT / "snapshot.json").read_text())
    atlas = atlas_fingerprint()
    source = snapshot["source"]
    if not source or any(c["source"] != source for c in snapshot["checks"].values()):
        raise ValueError("Mixed sources")
    terminal_data = samples(snapshot, require_recheck=True)
    inventory = provenance(snapshot)
    jobs, tables, requested = {}, {}, {}
    for t in (LINE, PARAM, ENDS, TOPO, NODE, TX, WD, FLOW, *PARAMETERS["transformer"]):
        field = {ENDS: "LINE_ID", TX: "ST_ID", WD: "TRANSFM_ID", FLOW: "PG_ID"}.get(
            t, "ID"
        )
        tables[t], requested[t] = index(t, source, jobs, field)
    winding_topology = {
        t: index(t, source, jobs, root=ROOT / "winding_topology") for t in (TOPO, NODE)
    }
    alternatives = {}
    for topology, table in TOPOLOGIES.items():
        root = ROOT / "alternates" / topology
        if table != TOPO and root.exists():
            links, checked = index(table, source, jobs, root=root)
            nodes, _ = index(NODE, source, jobs, root=root)
            alternatives[table] = (dict(tables, **{TOPO: links, NODE: nodes}), checked)
    folder = folder or ROOT.parent / "observations"
    folder.mkdir(exist_ok=True)
    from datetime import date, datetime, timedelta
    from epri_national_dispatch_bus.grid_history import CHINA, summarize, window

    days = {}
    now = datetime.now(CHINA)
    for path in sorted((ROOT / "days").glob("*.json")):
        if date.fromisoformat(path.stem) >= now.date():
            continue
        doc = json.loads(path.read_text())
        if doc["source"] != source or datetime.fromisoformat(
            doc["retrieved"]
        ).astimezone(CHINA).date() <= date.fromisoformat(path.stem):
            continue
        days[path.stem] = doc
    equivalents, eq_stations, eq_jobs = load_equivalents(snapshot)
    jobs.update(eq_jobs)
    changes = {}
    for day in sorted(
        set(days) | {str(date.fromisoformat(d) - timedelta(days=1)) for d in days}
    ):
        changes[day], event_jobs = load_events(snapshot, day)
        jobs.update(event_jobs)
    from .national_device_point import load_points

    select_points = load_points(snapshot, jobs)
    from epri_national_dispatch_bus.private_replay import database
    from .national_case_evidence import ATLAS

    with database(ATLAS.resolve()) as db:
        levels = {
            r["ID"]: r["LEVEL"]
            for r in (
                json.loads(raw)["attributes"]
                for (raw,) in db.execute(
                    "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key='model:SG_CON_PWRGRID_B'"
                )
            )
        }
    summary, daily = [], []
    for item, case in scopes():
        grid = item["grid_id"]
        if digest([VERSION, atlas, case]) != item["case_id"] or not grid.isdigit():
            raise ValueError("Atlas scope changed")
        stations = {r["id"]: r["station_id"] for r in case["buses"]}
        station_ids = set(stations.values())
        line_ids = {r["id"] for r in case["lines"]}
        if any(line_ids - requested[t] for t in (LINE, PARAM)):
            raise ValueError("Base and parameter retrieval incomplete")
        lines = [assess(r, stations, tables) for r in case["lines"]]
        alternate_lines = {}
        for table, (other, checked) in alternatives.items():
            alternate_lines[table] = [
                assess(r["atlas"], stations, other)
                for r in lines
                if "node_unverified" in r["gaps"]
                and r["terminals"]
                and all(t["end"]["ID"] in checked for t in r["terminals"])
            ]
        observed = {}
        for line in lines:
            for terminal in line["terminals"]:
                end = terminal["end"]
                key = str(end["ID"])
                if key in terminal_data:
                    sample = terminal_data[key]
                    observed[key] = sample
                    if any(not valid(r["ST_ID"]) for r in sample["rows"]):
                        line["gaps"] = sorted(
                            set(line["gaps"]) | {"measurement_station_missing"}
                        )
                    if any(
                        valid(r["ST_ID"]) and str(r["ST_ID"]) != str(end["ST_ID"])
                        for r in sample["rows"]
                    ):
                        line["gaps"] = sorted(
                            set(line["gaps"]) | {"measurement_station_conflict"}
                        )
        gaps = Counter(g for r in lines for g in r["gaps"])
        tx = [
            transformer_evidence(r, tables, requested, winding_topology)
            for station in sorted(station_ids)
            for r in tables[TX].get(station, [])
        ]
        tx_gaps = Counter("tx_" + g for t in tx for g in t["gaps"])
        loads = [
            r for station in sorted(station_ids) for r in equivalents.get(station, [])
        ]
        switch_events = {
            day: [r for r in rows if r["ST_ID"] in station_ids]
            for day, rows in changes.items()
        }
        from epri_national_dispatch_bus.operating_inputs import paired_ends

        instant = datetime.fromisoformat(snapshot["time"])
        pairs = [
            pair for line in lines for pair in paired_ends(line, observed, instant)
        ]
        device_counts, device_points = select_points(station_ids, tx)
        audit = coverage(lines, observed, pairs, snapshot["slot"])
        counts = dict(
            **audit["counts"],
            **device_counts,
            transformers_with_complete_nodes=sum(
                len(t["connections"]) in (2, 3)
                and len({c["node_id"] for c in t["connections"] if c["node_id"]})
                == len(t["connections"])
                and not any(
                    g in t["gaps"]
                    for g in ("winding_set_unverified", "winding_roles_unverified")
                )
                for t in tx
            ),
            alternate_topology_pairs=len(
                {
                    r["atlas"]["id"]
                    for group in alternate_lines.values()
                    for r in group
                    if not {"node_unverified", "ends_unverified"}.intersection(
                        r["gaps"]
                    )
                }
            ),
            **dict(tx_gaps),
            transformer_tests_with_numeric_pairs=sum(not r["gaps"] for r in tx),
            winding_links_queried=sum(
                c["gap"] != "topology_not_queried" for r in tx for c in r["connections"]
            ),
            windings_with_unique_node=sum(
                c["node_id"] is not None for r in tx for c in r["connections"]
            ),
            winding_rx_numeric=sum(
                number(w["R"]) and number(w["X"]) for t in tx for w in t["windings"]
            ),
            paired_lines=len({p["line_id"] for p in pairs}),
            paired_line_sources=len(pairs),
            switch_events=sum(len(switch_events[d]) for d in days),
            equivalent_stations_queried=len(eq_stations & station_ids),
            equivalent_loads=len(loads),
            equivalents_with_members=sum(bool(r["components"]) for r in loads),
            equivalents_with_signed_pq=sum(bool(r["signed_sums"]) for r in loads),
            transformers_windings_queried=sum(
                str(r["base"]["ID"]) in requested[WD] for r in tx
            ),
            transformers_with_two_or_three_windings=sum(
                len(r["windings"]) in (2, 3)
                and all(
                    str(w["ST_ID"]) == str(r["base"]["ST_ID"]) for w in r["windings"]
                )
                for r in tx
            ),
            terminals_topology_queried=sum(
                str(t["end"]["ID"]) in requested[TOPO]
                for r in lines
                for t in r["terminals"]
            ),
            unique_node_pairs=sum(
                not {"ends_unverified", "node_unverified"}.intersection(r["gaps"])
                for r in lines
            ),
            **{
                table + "_queried": sum(
                    str(t["base"]["ID"]) in requested[table] for t in tx
                )
                for table in PARAMETERS["transformer"]
            },
            line_terminals=sum(len(r["terminals"]) for r in lines),
            terminal_samples_requested=len(observed),
            terminals_with_values=sum(
                any(number(r.get(snapshot["slot"])) for r in v["rows"])
                for v in observed.values()
            ),
            lines=len(lines),
            parameter_rows=sum(len(r["parameters"]) for r in lines),
            rx_numeric=sum(
                len(r["parameters"]) == 1
                and all(number(r["parameters"][0][f]) for f in ("R", "X"))
                for r in lines
            ),
            lines_ends_queried=len(line_ids & requested[ENDS]),
            stations=len(station_ids),
            transformer_stations_queried=len(station_ids & requested[TX]),
            transformers=len(tx),
            windings=sum(len(r["windings"]) for r in tx),
        )
        point = {k: v for k, v in snapshot.items() if k != "values"}
        point["grid_totals_only"] = snapshot["values"][grid]
        info = dict(
            schema=SCHEMA,
            grid_id=grid,
            name=item["name"],
            case_id=item["case_id"],
            atlas_fingerprint=atlas,
            observation_time=point["time"],
            counts=counts,
            line_gaps=dict(gaps),
            blockers=BLOCKERS,
            real_power_flow_ready=False,
            grid_observation=point,
            scope=case["scope"],
            selection=case["selection"],
            excluded=case["excluded"],
            source_snapshot=case["source_snapshot"],
            terminal_source_inventory=inventory,
            power_flow_settings=tables[FLOW].get(grid, []),
        )
        temp = folder / (grid + ".tmp")
        with zipfile.ZipFile(
            temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3
        ) as archive:
            for day, doc in days.items():
                scoped = {k: doc[k] for k in ("source", "job_id", "retrieved", "table")}
                scoped["rows"] = [r for r in doc["rows"] if r["ID"] == grid]
                stats = summarize(grid, scoped["rows"], *window(day, 0, now))
                for code, values in stats["metrics"].items():
                    daily.append(
                        dict(
                            grid_id=grid,
                            name=item["name"],
                            day=day,
                            metric=code,
                            source_id=stats["data_source_id"],
                            job=doc["job_id"],
                            **values,
                        )
                    )
                archive.writestr(
                    f"history/{day}.json", json.dumps(scoped, allow_nan=False)
                )
            for day, events in switch_events.items():
                if any(
                    v["table"].endswith("_SIGNALCHANGE")
                    and v["filters"][0]["value"].startswith(day)
                    for v in jobs.values()
                ):
                    archive.writestr(
                        f"switches/{day}.json", json.dumps(events, allow_nan=False)
                    )
            archive.writestr(
                "README.txt",
                """仅用于核查国调原始资料，不能直接用于潮流或运行决策。
manifest.json 中的时间仅对应 grid_totals_only 和按该分钟选取的 terminal_samples。
11032001 调度口径发受电有功功率，51032001 含低压分布式口径发受电有功功率，13052001 接入电网口径风电电力。
checks 是全表指定小时的记录数，annual 是按年表返回的记录数。均不等于有效设备数。
atlas_station_layers 是筛选范围，不表示物理母线。lines 中 atlas 与 base 分别保留冻结目录和后取台账。
transformers 按入选线路厂站和电压码检索。端子、绕组、试验参数、拓扑仅按已取回记录列出。
alternate_lines 按备用拓扑表分别核对两端，禁止将不同拓扑表的节点直接拼接。
terminal_samples 按 ACLINEEND_ID 关联，保留各数据源，空值和重复观测未经替换或合并。
terminal_coverage 按端点统计同源有功无功、节点类型和分来源配对数。各来源可能覆盖相同线路，不能相加当作线路总数。
paired_lines 按线路起止站顺序列出同源同刻、两端均有的有功无功原值。未推定方向或损耗。
switches 按厂站归属列出事件原码，未发生变位的设备无初态依据。只允许回放目标时刻及之前的记录。
equivalents 按构成表 SYMBOL 和同源同刻 P/Q 计算候选和值。未核实有效期、方向、接线和基准，不能用作节点注入。
device_points 保留同刻机组有功无功、绕组抽头位置，按来源分组，空值或重复时不产生 values。未推定设备投运状态。
静态资料跨任务采集。_job 对应 collection_jobs 中的取数任务，不证明同一事务或量测质量。
""",
            )
            for name, value in (
                ("manifest", info),
                ("device_points", device_points),
                ("atlas_station_layers", case["buses"]),
                ("lines", lines),
                ("alternate_lines", alternate_lines),
                ("terminal_samples", observed),
                ("paired_lines", pairs),
                ("terminal_coverage", audit),
                ("transformers", tx),
                ("equivalents", loads),
                ("collection_jobs", jobs),
            ):
                archive.writestr(
                    name + ".json",
                    json.dumps(value, ensure_ascii=False, allow_nan=False),
                )
        with temp.open("rb") as f:
            sha = hashlib.file_digest(f, "sha256").hexdigest()
        temp.replace(folder / (sha + ".zip"))
        summary.append(
            dict(
                grid_id=grid,
                name=item["name"],
                level=levels[grid],
                case_id=item["case_id"],
                counts=counts,
                line_gaps=dict(gaps),
                sha256=sha,
                observation_time=point["time"],
            )
        )
    if {r["grid_id"] for r in summary} != set(snapshot["values"]):
        raise ValueError("Grid set changed")
    with (folder / "coverage.csv").open("w", encoding="utf-8-sig", newline="") as f:
        count_keys = sorted({k for r in summary for k in r["counts"]})
        keys = sorted({k for r in summary for k in r["line_gaps"]})
        writer = csv.DictWriter(
            f, ["grid_id", "name", "observation_time", *count_keys, *keys, "sha256"]
        )
        writer.writeheader()
        for r in summary:
            writer.writerow(
                {
                    **{
                        k: r[k]
                        for k in ("grid_id", "name", "observation_time", "sha256")
                    },
                    **{k: r["counts"].get(k, 0) for k in count_keys},
                    **{k: r["line_gaps"].get(k, 0) for k in keys},
                }
            )
    with (folder / "daily.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            [
                "grid_id",
                "name",
                "day",
                "metric",
                "source_id",
                "job",
                "observed_minutes",
                "missing_minutes",
                "minimum",
                "minimum_time",
                "maximum",
                "maximum_time",
                "observed_mean",
            ],
        )
        writer.writeheader()
        writer.writerows(daily)
    tmp = folder / "catalog.tmp"
    tmp.write_text(
        json.dumps(
            dict(
                schema=SCHEMA,
                atlas_fingerprint=atlas,
                source_fingerprint=source,
                cases=summary,
                real_power_flow_ready=False,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
    tmp.replace(folder / "catalog.json")
    print(len(summary), summary[0]["counts"], summary[0]["line_gaps"])


if __name__ == "__main__":
    build()
