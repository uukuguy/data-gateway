"""Opt-in MCP acceptance of de-identified national Atlas intents and catalog parity."""
import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path

from data_gateway.client import connect
from epri_national_dispatch_bus.measurements import ROUTES, METHOD_OBJECT_CODE, OBJ_ID_EXPECTED_TABLE

# One normalized discovery request per sampled instruction. No user/session identifiers.
# Inputs preserve explicit source codes, including the conflicting wind terminology.
CASES = [
    ("电网", "安徽电网", ["调度口径风电有功功率", "含低压分布式光伏发电电力", "电网含低压分布发受电电力"], ["16012001", "51112001", "51032001"]),
    ("电网", "河北电网", ["调度口径风电有功功率", "含低压分布式光伏发电电力", "含低压分布发受电电力"], ["16012001", "51112001", "51032001"]),
    ("电网", "河北电网", ["调度口径新能源总出力", "电网含低压分布发受电电力"], ["needs_component_selection", "51032001"]),
    ("电网", "河北电网", ["16012001"], ["16012001"]),
    ("电网", "东北电网", ["13032001"], ["13032001"]),
    ("电网", None, ["风电出力"], ["16012001"]),
    ("电网", None, ["调度口径风电有功功率"], ["16012001"]),
    ("电网", "河北电网", ["13052001", "51032001"], ["13052001", "51032001"]),
    ("电网", None, ["13052001", "51112001", "51032001"], ["13052001", "51112001", "51032001"]),
    ("电网", "北京电网", ["发电有功"], ["11012001"]),
    ("电网", None, ["储能电站额定容量"], ["needs_metric_disambiguation"]),
    ("电网", "北京电网", ["频率"], ["00001001"]),
    ("断面", None, ["正向限额（中长期）", "反向限额（中长期）"], ["00002032", "00002033"]),
    ("断面", None, ["限额"], ["needs_metric_disambiguation"]),
    ("发电机", None, ["有功功率"], ["00002001"]),
    ("电厂", None, ["电厂发电有功功率"], ["30022001"]),
    ("直流系统", None, ["输电功率"], ["00002001"]),
]


async def validate(session):
    async def call(tool, **kwargs):
        result = await session.call_tool(tool, kwargs)
        packet = result.structuredContent
        if not packet or packet["status"] not in ("ok", "partial"):
            raise RuntimeError(f"{tool} failed")
        return packet["data"]

    async def page_choices(goal):
        ids, page, decision = [], 1, None
        for _ in range(50):
            data = await call("discover_national_bus", business_goal=goal, object_name="安徽电网",
                              choice_page=page, choice_page_size=8)
            point = next(item for item in data["choice_points"] if item["kind"] == "metric_scope")
            current = (point["total_candidates"], point["recommended_option_id"], data["business_resolution"]["next_actions"])
            if decision is not None and current != decision:
                raise ValueError("Paging changed a decision")
            decision = current
            for candidate in point["candidates"]:
                if "history" not in candidate:
                    raise ValueError("Missing candidate history")
                ids.append(candidate["MEAS_ID"])
            page = point["next_choice_page"]
            if page is None:
                break
        if page is not None or len(ids) != len(set(ids)) or len(ids) != decision[0]:
            raise ValueError("Incomplete or duplicate metric candidates")
        return len(ids)

    owners = {}
    async def catalog(mode):
        keys = Counter()
        methods = Counter()
        for page in range(1, 51):
            data = await call("search_national_directory", kind="metrics",
                              access_mode=mode, page_index=page, limit=200)
            for row, codes in zip(data["rows"], data["codes"], strict=True):
                key = tuple(str(codes.get(k) or row.get(k) or "") for k in
                            ("OBJ_ID", "MEAS_ID", "GEN_TYPE", "OWNER", "TABLE_NAME_ENG", "NAME_CHN"))
                keys[key] += 1
                owner = row["metric_owner"]
                if not owner["object_table"] or owner["object_code"] != key[0]:
                    raise ValueError("Unresolved object ownership")
                if owners.setdefault(key[0], owner["object_table"]) != owner["object_table"]:
                    raise ValueError("Inconsistent metric ownership")
                method = row.get("measurement_method")
                if method:
                    if METHOD_OBJECT_CODE[method] != key[0]:
                        raise ValueError("Object type and measurement route disagree")
                    methods[method] += 1
            if not data["next_page"]:
                if sum(keys.values()) != data["reported_count"] or set(methods) != set(ROUTES):
                    raise ValueError("Incomplete metric catalog or missing routes")
                return keys, methods
        raise ValueError("Catalog exceeded page budget")

    live, methods = await catalog("source")
    cached, _ = await catalog("cache")
    if live != cached:
        raise ValueError("Live and cached metric declarations differ")
    # Filtering must happen before pagination. Compare each route with all
    # declarations for its object, including the inverse table conflict.
    by_table = {table: method for method, (_, table) in ROUTES.items()}
    for code, table in OBJ_ID_EXPECTED_TABLE.items():
        method = by_table.get(table)
        expected_ids = Counter(k[1] for k in live.elements() if k[0] == code)
        if not expected_ids:
            continue
        for mode in ("source", "cache"):
            ids = Counter()
            for page in range(1, 51):
                data = await call("search_national_directory", kind="metrics", table=table,
                                  access_mode=mode, page_index=page, limit=200)
                for row in data["rows"]:
                    owner = row["metric_owner"]
                    if (owner["object_table"], owner["object_code"], owner["measurement_method"]) != (table, code, method):
                        raise ValueError(f"Incorrect metric owner on {table}")
                    ids[row["MEAS_ID"]] += 1
                if not data["next_page"]:
                    break
            if ids != expected_ids or data["next_page"]:
                raise ValueError(f"Incomplete {mode} route {table}")
    failures = []
    for i, (kind, name, goals, expected) in enumerate(CASES, 1):
        data = await call("discover_national_bus", object_type=kind, object_name=name,
                          business_goals=goals)
        rows = data["business_resolutions"]
        actual = [r.get("metric", {}).get("MEAS_ID") or r["state"] for r in rows]
        if actual != expected or (name and not all(r.get("object") for r in rows)):
            failures.append(dict(case=i, actual=actual))
    choices = {goal: await page_choices(goal) for goal in ("风电", "光伏", "负荷")}
    print(json.dumps(dict(declarations=sum(live.values()), methods=methods, cases=len(CASES),
                          object_types=len(owners), choice_totals=choices,
                          hits=len(CASES)-len(failures), failures=failures), ensure_ascii=False))
    if len(failures) >= len(CASES) / 10:
        raise SystemExit(1)


async def validate_feedback(session):
    """An explicit live acceptance run checks source history after an optional six-point binding refresh."""
    window = dict(start_time="2026-12-01T12:00:00+08:00", end_time="2026-12-01T12:06:00+08:00")

    async def discover(allow_lookup=False):
        result = await session.call_tool("discover_national_bus", dict(
            business_goal="风电", object_name="安徽电网", choice_page_size=50, **window))
        packet = result.structuredContent
        if packet["status"] != "ok" or packet["provenance"]["source_requests"] != 0:
            raise ValueError("Expected warm local discovery")
        resolution = packet["data"]["business_resolution"]
        action, = resolution["next_actions"]
        args = action["arguments"]
        if (args["object_ids"] != [resolution["object"]["id"]]
                or args["method"] != "PwrgridConMeasure" or args["metric_id"] != "16012001"
                or args["sample_minutes"] != 1 or any(args[k] != v for k, v in window.items())):
            raise ValueError("Unexpected measurement route or window")
        # A new grid generation invalidates prior binding evidence. Re-establish
        # only the exact requested binding before measuring warm-cache feedback.
        if allow_lookup and action["tool"] == "discover_national_measurements" and args.get("lookup_source") is True:
            binding = (await session.call_tool(action["tool"], args)).structuredContent
            if binding["status"] != "ok":
                raise ValueError("Cannot establish a unique measurement binding")
            plan, = binding["provenance"]["next_actions"]
            if (plan["tool"] != "prepare_national_measurement_query" or any(
                    plan["arguments"].get(k) != v for k, v in args.items() if k != "lookup_source")):
                raise ValueError("Binding lookup changed measurement arguments")
            initial = (await session.call_tool(plan["tool"], plan["arguments"])).structuredContent
            if (initial["status"] != "ok" or initial["data"]["state"] != "succeeded"
                    or initial["data"]["point_count"] != 6):
                raise ValueError("Failed to establish feedback history")
            print(json.dumps(dict(binding_reverified=True, initial_points=6)))
            return await discover()
        if (action["tool"] != "prepare_national_measurement_query"
                or resolution.get("data_source_origin") != "verified_atlas_history"):
            raise ValueError("Expected verified source history")
        history, = [c["history"] for point in resolution["choice_points"]
                    if point["kind"] == "metric_scope" and point["history_scope"] == "object_metric"
                    for c in point["candidates"] if c["MEAS_ID"] == args["metric_id"]]
        return args, history

    args, before = await discover(allow_lookup=True)
    response = await session.call_tool("prepare_national_measurement_query", args)
    packet = response.structuredContent
    if (packet["status"] != "ok" or packet["provenance"]["source_requests"] != 1
            or packet["data"]["state"] != "succeeded" or packet["data"]["point_count"] != 6):
        raise ValueError("Expected six points in a single source call")
    repeated, after = await discover()
    delta = after["usage_count"] - before["usage_count"]
    if (args != repeated or delta != 1 or after["last_point_count"] != 6
            or after["status"] != "verified_non_empty" or not after["last_verified_at"]):
        raise ValueError("Unexpected observation history or concurrent usage")
    print(json.dumps(dict(source_requests=[0, 1, 0], usage_delta=delta, points=after["last_point_count"])))


async def validate_relations(session):
    """Read one bounded model page per configured type and audit one-hop target checks."""
    from epri_national_dispatch_bus.directory_projection import CORE_TABLES

    totals, gaps = Counter(), Counter()
    for table, meta in CORE_TABLES.items():
        columns = ["ID", *[r["source_field"] for r in meta["relations"]]]
        if table not in {"SG_DEV_TOWER_B", "SG_CON_CPSMNODE_B", "SG_DEV_ACLINESEG_B"}:
            columns.append("NAME")
        response = await session.call_tool("query_national_model_records", dict(
            table=table, columns=columns, page_size=50, access_mode="source"))
        packet = response.structuredContent
        if not packet or packet["status"] not in {"ok", "partial"}:
            raise ValueError(f"Live model read failed for {table}")
        data, evidence = packet["data"], packet["provenance"]
        if not data["rows"] or not 1 <= evidence["source_requests"] <= 7:
            raise ValueError(f"Unconfirmed model read or budget exceeded for {table}")
        totals.update(models=1, rows=len(data["rows"]), source_calls=evidence["source_requests"])
        confirmed = set()
        for link in data.get("object_relations", []):
            if not link["target_verified"]:
                raise ValueError(f"Unverified target in {table}")
            confirmed.add((link["row_index"], link["field"]))
        totals["links"] += len(confirmed)
        blocked = set()
        for gap in data.get("relation_gaps", []):
            gaps[gap["reason"]] += 1
            blocked.add((gap["row_index"], gap["field"]))
        if confirmed & blocked:
            raise ValueError(f"Blocked link still present for {table}")
        if blocked and packet["status"] != "partial":
            raise ValueError(f"Missing partial status for {table}")
        facts = evidence.get("directory_facts", {})
        if "NAME" in columns and not facts.get("objects"):
            raise ValueError(f"Missing object projection for {table}")
        projected = {o["object_ref"]["object_id"]: o for o in facts.get("objects", [])}
        for index, field in blocked:
            oid = data["codes"][index].get("ID") or data["rows"][index]["ID"]
            if any(r["field"] == field for r in projected.get(oid, {}).get("relations", [])):
                raise ValueError(f"Projection restored blocked link for {table}")
    print(json.dumps(dict(totals=totals, gaps=gaps)))
    if set(gaps) - {"target_not_found", "unresolved_reference_type"}:
        raise ValueError("Incomplete relation audit")


async def validate_groups(session, *, weekly=False):
    """Read model identities and metadata only. Keep binding and value jobs separate."""
    window = dict(start_time="2026-12-01T00:00:00+08:00", end_time="2026-12-08T00:00:00+08:00")

    async def discover(**args):
        response = await session.call_tool("discover_national_bus", args)
        packet = response.structuredContent
        if not packet or packet["status"] != "ok" or packet.get("gaps"):
            raise ValueError("Incomplete live group discovery, inspect membership and choices")
        group = packet["data"].get("group_summary")
        if group:
            refs = packet["provenance"]["directory_facts"]["objects"]
            if Counter(r["object_ref"]["object_id"] for r in refs) != Counter(
                    member["id"] for member in group["members"]):
                raise ValueError("Directory projection omitted group members")
        return packet["data"], packet["provenance"]["next_actions"]

    counts = {}
    for kind, goal, method, size, params in [
        ("发电机", "有功功率", "GeneratorDevMeasure", 8, dict(plant_name="白鹤滩左岸电厂")),
        ("直流系统", "输电功率", "HvdcsysConMeasure", 2, dict(object_names=["鲁固直流", "高岭直流"])),
    ]:
        data, actions = await discover(object_type=kind, business_goal=goal, **params, **window)
        if data["group_summary"]["total_members"] != size or data["group_summary"]["requested_window_verified"]:
            raise ValueError("Group summary count or coverage is wrong")
        group = data["object_group"]
        members = {item["object"]["id"] for item in group["members"]}
        if (group["state"] != "actions_ready" or group["requested_window_verified"]
                or group["total_members"] != size or len(members) != size):
            raise ValueError("Unexpected group membership or coverage claim")
        covered = []
        for action in actions:
            args = action["arguments"]
            if (action["tool"] not in {"discover_national_measurements", "prepare_national_measurement_query"}
                    or args["method"] != method or args["metric_id"] != "00002001"
                    or any(args[k] != v for k, v in window.items())
                    or not 1 <= len(args["object_ids"]) <= 10):
                raise ValueError("Group method, metric, batch or window mismatch")
            covered.extend(args["object_ids"])
        if Counter(covered) != Counter(members):
            raise ValueError("Group action duplicates or omits members")
        counts[method] = dict(members=size, batches=len(actions))
    data, actions = await discover(business_goal="省间通道")
    groups = {a["arguments"]["table"]: a["arguments"]["group_by"] for a in actions
              if a["tool"] == "prepare_national_query"}
    if groups != {
        "SG_CON_CONNECTIONLINE_B": ["PG1", "PG2", "CONNECTIONLINE_TYPE"],
        "SG_CON_HVDCSYS_B": ["SEND_PG", "RECEIVE_PG", "VOLTAGE_TYPE", "OPERATE_STATE"],
        "SG_CON_SECTION_B": ["GRID_ID", "SECTION_TYPE", "RUNNING_STATE"],
    } or data["topology"]["coverage_verified"] or not any(
        a["tool"] == "search_national_directory" and a["arguments"].get("object_code") == "0401"
        and a["arguments"].get("query") == "限额" for a in actions
    ):
        raise ValueError("Incomplete topology navigation")
    first = data["topology"]["province_summary"]
    seen, totals = set(), Counter()
    for index in range(1, 101):
        page, _ = await discover(business_goal="省间通道", choice_page=index, choice_page_size=50)
        summary = page["topology"]["province_summary"]
        if summary["model_generations"] != first["model_generations"]:
            raise ValueError("Model generation changed while paging")
        for row in summary["groups"]:
            key = row["kind"], tuple(row["grid_ids"]), row["voltage_code"], row["state_code"]
            if key in seen or len(set(row["grid_ids"])) != 2 or row["model_count"] <= 0:
                raise ValueError("Duplicate or invalid province group")
            seen.add(key)
            totals[row["kind"]] += row["model_count"]
        if summary["next_choice_page"] is None:
            break
    if len(seen) != first["total_groups"] or any(
            totals[k] != first["counts"].get(k + "_cross_province", 0) for k in ("ac", "dc")):
        raise ValueError("Incomplete province groups")
    from datetime import datetime, timedelta, timezone
    zone = timezone(timedelta(hours=8))
    before = datetime.now(zone).date()
    relative, ready = await discover(object_type="发电机", business_goal="有功功率",
                                     plant_name="白鹤滩左岸电厂", relative_window="近一周")
    resolved = relative["resolved_window"]
    start, end = (datetime.fromisoformat(resolved[k]) for k in ("start_time", "end_time"))
    if (end.date() not in (before, datetime.now(zone).date()) or end.tzinfo != zone
            or end.time() != datetime.min.time() or end-start != timedelta(days=7)
            or not ready or any(a["arguments"][k] != resolved[k] for a in ready
                                for k in ("start_time", "end_time"))):
        raise ValueError("Incorrect relative window or action")
    if weekly:
        hourly, plans = await discover(object_type="发电机", business_goal="有功功率",
                                       plant_name="白鹤滩左岸电厂", relative_window="近一周", sample_minutes=60)
        if hourly["resolved_window"] != resolved:
            raise ValueError("Business day changed during verification")
        expected = {r["id"] for r in hourly["group_summary"]["members"]}
        if len(expected) != 8:
            raise ValueError("Unexpected hourly membership")
        for _ in range(2):
            plan, = plans
            tool, kw = plan["tool"], dict(plan["arguments"])
            if (tool not in ("discover_national_measurements", "prepare_national_measurement_query")
                    or len(kw["object_ids"]) != 8 or set(kw["object_ids"]) != expected
                    or kw["sample_minutes"] != 60 or kw["method"] != "GeneratorDevMeasure"
                    or kw["metric_id"] != "00002001"
                    or any(kw[k] != resolved[k] for k in ("start_time", "end_time"))):
                raise ValueError("Unexpected weekly action")
            if tool == "prepare_national_measurement_query":
                kw.update(wait_seconds=15, inline_limit=10)
            packet = (await session.call_tool(tool, kw)).structuredContent
            if tool == "prepare_national_measurement_query":
                break
            plans = packet["provenance"]["next_actions"]
        else:
            raise ValueError("Weekly measurement not ready")
        job = packet["data"]
        for _ in range(3):
            if job["state"] not in ("running", "pending", "queued", "partial", "paused"):
                break
            await asyncio.sleep(3)
            response = await session.call_tool("fetch_national_measurements", dict(job_id=job["job_id"], max_calls=20))
            job = response.structuredContent["data"]
        if (job["state"] != "succeeded" or job["point_count"] != 8 * 168
                or job["expected_point_count"] != 8 * 168 or job["data_coverage"] != "verified"):
            raise ValueError(f"Weekly coverage incomplete, state={job.get('state')}")
        print(json.dumps(dict(hourly_points=job["point_count"], complete_shards=job["completed_shards"])))
    quality, relations = Counter(), Counter()
    ids, versions = set(), None
    for index in range(1, 201):
        page, actions = await discover(business_goal="省间断面", object_type="断面", choice_page=index, choice_page_size=50)
        summary = page["section_summary"]
        paging = page["batch_summary"]
        if (paging["total_pages"] != (summary["total_candidates"] + 49) // 50
                or paging["stop"] != (index == paging["total_pages"])
                or paging["stop"] != (not actions)):
            raise ValueError("Incorrect section stop condition")
        if (paging["state"] != "candidates_only" or paging["operating_area_verified"]
                or paging["complete_inventory"] or paging["member_quality"] != summary["member_quality"]
                or summary["grid_manager_coverage"].get("not_checked")
                or any(c.get("not_checked") for c in summary["endpoint_checks"].values())):
            raise ValueError("Missing evidence or unsupported operating area")
        versions = versions or summary["model_generations"]
        if versions != summary["model_generations"]:
            raise ValueError("Section generation changed while paging")
        for row in summary["candidates"]:
            if row["section_id"] in ids or not row["cross_device_count"] or not row["cross_grid_pairs"]:
                raise ValueError("Duplicate or unsupported section")
            ids.add(row["section_id"])
            relations[row["grid_relation"]] += 1
            if row["operating_area_verified"] or paging["grid_relations"] != summary["grid_relations"]:
                raise ValueError("Grid hierarchy cannot prove operating territory")
            declared = row["declared_members"]
            status = ("missing" if declared in (None, "") else
                      "matched" if str(declared) == str(row["member_rows"]) else "different")
            if row["member_count_matches"] != (status == "matched") or row["member_count_status"] != status:
                raise ValueError("Incorrect section membership comparison")
            quality[status] += 1
            quality["with_unclassified_rows"] += int(row["unclassified_rows"] > 0)
        if summary["next_choice_page"] is None:
            break
        if actions[0]["arguments"]["choice_page"] != index + 1:
            raise ValueError("Invalid section continuation")
    if Counter(summary["member_quality"]) != quality or Counter(summary["grid_relations"]) != relations:
        raise ValueError("Section totals differ from paged evidence")
    if not ids or len(ids) != summary["total_candidates"] or summary["next_choice_page"]:
        raise ValueError("Incomplete section results")
    print(json.dumps(dict(section_candidates=len(ids), member_quality=quality, grid_relations=relations, endpoint_checks=summary["endpoint_checks"], manager_coverage=summary["grid_manager_coverage"], groups=counts, topology_plans=len(groups), province_groups=len(seen),
                          model_counts=first["counts"], values_checked=weekly)))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--live-feedback", action="store_true",
                        help="Also execute a six-minute wind measurement and check persisted usage")
    parser.add_argument("--live-relations", action="store_true",
                        help="Read up to 50 models per type and verify live references and gaps")
    parser.add_argument("--live-groups", action="store_true",
                        help="Verify plant membership, two DC systems and topology action plans")
    parser.add_argument("--live-weekly", action="store_true",
                        help="Also run live groups and verify eight generators over seven complete Beijing days")
    args = parser.parse_args()
    config = json.loads(args.connection.read_text())
    scheme, token = config["headers"]["Authorization"].split(" ", 1)
    if scheme != "Bearer" or not token:
        raise ValueError("Expected bearer authentication")
    os.environ["DATA_GATEWAY_TOKEN"] = token
    async with connect(None, config["url"]) as session:
        await validate(session)
        if args.live_groups or args.live_weekly:
            await validate_groups(session, weekly=args.live_weekly)
        if args.live_feedback:
            await validate_feedback(session)
        if args.live_relations:
            await validate_relations(session)


if __name__ == "__main__":
    asyncio.run(main())
