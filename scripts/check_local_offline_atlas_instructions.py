"""End-to-end verification of local offline National Dispatch Atlas workflows (no live source access)."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
CONNECTION = ROOT / "runtime/connections/local-integration.json"


def _assert_no_live(packet: dict, label: str) -> None:
    prov = packet.get("provenance") or {}
    if prov.get("source_requests", 0) != 0:
        raise AssertionError(f"{label}: expected source_requests == 0, got {prov.get('source_requests')}")
    if prov.get("source_accessed"):
        raise AssertionError(f"{label}: unexpected source_accessed=True")


async def _call(session: ClientSession, name: str, args: dict, *, allow_error: bool = False) -> tuple[bool, dict]:
    res = await session.call_tool(name, args)
    sc = res.structuredContent or {}
    if not allow_error and res.isError:
        raise AssertionError(f"{name} returned MCP error for args={args}: {sc}")
    return bool(res.isError), sc


async def _prepare_fetch_read(session: ClientSession, args: dict, *, label: str, read_limit: int = 200) -> dict:
    _, prep = await _call(session, "prepare_national_measurement_query", args)
    _assert_no_live(prep, f"{label}:prepare")
    job_id = prep["data"]["job_id"]
    _, fetched = await _call(
        session,
        "fetch_national_measurements",
        dict(job_id=job_id, max_calls=20, inline_limit=20),
    )
    _assert_no_live(fetched, f"{label}:fetch")
    _, read = await _call(session, "read_national_measurements", dict(job_id=job_id, limit=read_limit))
    _assert_no_live(read, f"{label}:read")
    if read.get("status") != "ok":
        raise AssertionError(f"{label}: read status={read.get('status')}")
    return dict(job_id=job_id, prep=prep["data"], fetch=fetched["data"], read=read["data"])


async def main() -> None:
    conn = json.loads(CONNECTION.read_text())
    async with httpx.AsyncClient(headers=conn["headers"], trust_env=False, timeout=90.0) as hc:
        async with streamable_http_client(conn["url"], http_client=hc) as (reader, writer, _):
            async with ClientSession(reader, writer) as s:
                await s.initialize()

                # 1. Resources: instance-profile/v1 & directory-facts/v1
                prof = json.loads((await s.read_resource("gateway://instance-profile/v1")).contents[0].text)
                assert prof.get("active_source") == "epri-national-dispatch-bus", prof
                assert prof.get("data_environment") == "private_offline_replay", prof
                dfacts = json.loads((await s.read_resource("gateway://directory-facts/v1")).contents[0].text)
                metrics_list = dfacts.get("metrics") or []
                unknown_units = sum(
                    1
                    for m in metrics_list
                    if m.get("unit_status") == "unit_unknown" or m.get("unit") == "unit_unknown"
                )
                assert len(metrics_list) > 0 and unknown_units == 0, (len(metrics_list), unknown_units)
                print("[1/14] resources PASS: metrics=", len(metrics_list), "unit_unknown=", unknown_units)

                # 2. discover_data_capabilities -> prepare -> fetch -> analyze on Anhui & Zhejiang 2026-12-19
                goals_pen = ["调度口径风电有功功率", "含低压分布式光伏发电电力", "电网含低压分布发受电电力"]
                for grid in ("安徽电网", "浙江电网"):
                    _, cap = await _call(
                        s,
                        "discover_data_capabilities",
                        dict(
                            object_name=grid,
                            business_goals=goals_pen,
                            start_time="2026-12-19T00:00:00+08:00",
                            end_time="2026-12-20T00:00:00+08:00",
                            sample_minutes=1,
                        ),
                    )
                    _assert_no_live(cap, f"cap_{grid}")
                    assert cap["status"] == "ok" and cap["data"]["state"] == "ready", cap["data"]
                    actions = cap["provenance"]["next_actions"]
                    assert len(actions) == 3, actions
                    inputs = []
                    for alias, act in zip(("wind", "pv", "received"), actions, strict=True):
                        res = await _prepare_fetch_read(s, act["arguments"], label=f"{grid}:{alias}", read_limit=50)
                        assert res["read"]["unit"] == "MW", res["read"]
                        assert res["read"]["point_count"] == 1440, res["read"]["point_count"]
                        inputs.append(dict(alias=alias, job_id=res["job_id"]))
                    _, aligned = await _call(
                        s,
                        "analyze_national_measurement_series",
                        dict(
                            inputs=inputs,
                            expressions=[
                                dict(name="pct", op="ratio", numerator=["wind", "pv"], denominator="received", scale=100)
                            ],
                        ),
                    )
                    _assert_no_live(aligned, f"analyze_{grid}")
                    assert aligned["status"] == "ok", aligned
                    (entry,) = aligned["data"]["results"]
                    assert entry["aligned_valid_count"] == 1440, entry
                print("[2/14] capabilities+align 2026-12-19 PASS: 安徽电网 & 浙江电网 aligned=1440")

                # 3. Summer peak 2026-07-15 15m window
                _, sum_bus = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="电网",
                        object_name="江苏电网",
                        business_goals=["51112001"],
                        start_time="2026-07-15T00:00:00+08:00",
                        end_time="2026-07-16T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(sum_bus, "summer_bus")
                assert sum_bus["data"]["window_check"]["state"] == "complete", sum_bus["data"]["window_check"]
                sum_act = sum_bus["provenance"]["next_actions"][0]["arguments"]
                sum_res = await _prepare_fetch_read(s, sum_act, label="summer_jiangsu", read_limit=200)
                assert sum_res["read"]["point_count"] == 96 and sum_res["read"]["unit"] == "MW"
                print("[3/14] summer peak 2026-07-15 15m PASS: pt_count=96 unit=MW")

                # 4. Safe refusals
                _, hb = await _call(
                    s,
                    "discover_data_capabilities",
                    dict(
                        object_name="河北电网",
                        business_goals=goals_pen,
                        start_time="2026-12-01T00:00:00+08:00",
                        end_time="2026-12-02T00:00:00+08:00",
                        sample_minutes=1,
                    ),
                )
                assert hb["data"]["state"] == "no_complete_window", hb["data"]
                _, uncap = await _call(
                    s,
                    "discover_data_capabilities",
                    dict(
                        object_name="安徽电网",
                        business_goals=goals_pen,
                        start_time="2026-11-11T00:00:00+08:00",
                        end_time="2026-11-12T00:00:00+08:00",
                        sample_minutes=1,
                    ),
                )
                assert uncap["data"]["state"] == "no_complete_window", uncap["data"]
                _, amb = await _call(
                    s,
                    "discover_data_capabilities",
                    dict(
                        object_name="安徽电网",
                        business_goals=["储能电站额定容量"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=1,
                    ),
                )
                assert amb["data"]["checks"][0]["state"] == "needs_clarification", amb["data"]
                is_err, _ = await _call(
                    s,
                    "search_national_directory",
                    dict(kind="metrics", query="风电", access_mode="source"),
                    allow_error=True,
                )
                assert is_err, "Expected access_mode=source directory call to fail"
                is_err2, _ = await _call(
                    s,
                    "query_national_model_records",
                    dict(table="SG_CON_PWRGRID_B", columns=["ID", "NAME"], access_mode="source"),
                    allow_error=True,
                )
                assert is_err2, "Expected access_mode=source model call to fail"
                print("[4/14] safe refusals PASS")

                # 5. Zero-hit graceful degradation
                for ot, goal in [
                    ("电网", "51032001"),
                    ("电厂", "电厂发电有功功率"),
                    ("直流系统", "输电功率"),
                    ("断面", "断面有功"),
                    ("换流器", "网侧有功"),
                    ("变电站", "有功功率"),
                ]:
                    is_err, res = await _call(
                        s,
                        "discover_national_bus",
                        dict(object_type=ot, object_name=f"不存在_{ot}_XYZ", business_goal=goal),
                    )
                    assert not is_err and res.get("status") != "error", (ot, res)
                    br_state = res["data"]["business_resolution"]["state"]
                    if ot == "变电站":
                        assert br_state in (
                            "needs_object_disambiguation",
                            "needs_metric_disambiguation",
                            "metric_definition_unresolved",
                        ), (ot, br_state)
                    else:
                        assert br_state == "needs_object_disambiguation", (ot, br_state)
                for kind in ("tables", "types", "fields", "metrics"):
                    is_err, res = await _call(
                        s, "search_national_directory", dict(kind=kind, query="绝对不存在_XYZ_999")
                    )
                    assert not is_err and res["status"] == "ok" and res["data"]["rows"] == [], (kind, res)
                    _assert_no_live(res, f"dir_miss_{kind}")
                is_err, mres = await _call(
                    s,
                    "query_national_model_records",
                    dict(
                        table="SG_CON_PLANT_B",
                        columns=["ID", "NAME"],
                        filters=[dict(field="NAME", op="eq", value="绝对不存在电厂_XYZ_999")],
                    ),
                )
                assert not is_err and mres["status"] == "ok" and mres["data"]["rows"] == [], mres
                _assert_no_live(mres, "model_miss")
                print("[5/14] zero-hit degradation PASS")

                # 6. Topology Atlas instructions
                _, sec_top = await _call(
                    s, "discover_national_bus", dict(business_goal="省间断面", choice_page_size=50)
                )
                _assert_no_live(sec_top, "interprov_section")
                assert sec_top["status"] == "ok" and sec_top["data"]["section_summary"]["sections"] > 0
                _, ch_top = await _call(
                    s, "discover_national_bus", dict(business_goal="省间通道", choice_page_size=50)
                )
                _assert_no_live(ch_top, "interprov_channel")
                assert ch_top["status"] == "ok" and "province_summary" in ch_top["data"]["topology"]
                print("[6/14] topology Atlas (省间断面 & 省间通道) PASS")

                # 7. Whole-plant generator instruction
                _, zhw = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="发电机",
                        plant_name="张河湾",
                        business_goal="有功功率",
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(zhw, "plant_all_gens")
                assert zhw["status"] == "ok"
                assert zhw["data"]["group_summary"]["total_members"] == 4, zhw["data"]["group_summary"]
                assert zhw["data"]["group_summary"]["resolved_members"] == 4, zhw["data"]["group_summary"]
                g_actions = zhw["provenance"]["next_actions"]
                g_act = next(
                    a
                    for a in g_actions
                    if "110113000000000003" in a["arguments"].get("object_ids", [])
                )
                assert g_act["tool"] in (
                    "discover_national_measurements",
                    "prepare_national_measurement_query",
                ), g_act
                if g_act["tool"] == "prepare_national_measurement_query":
                    prep_args = dict(g_act["arguments"], object_ids=["110113000000000003"])
                else:
                    _, dm_gen = await _call(
                        s,
                        "discover_national_measurements",
                        dict(g_act["arguments"], object_ids=["110113000000000003"]),
                    )
                    _assert_no_live(dm_gen, "dm_gen")
                    cands = dm_gen["data"]["candidate_bindings"]
                    assert len(cands) >= 1
                    prep_args = dict(
                        method=cands[0]["method"],
                        object_ids=cands[0]["object_ids"],
                        metric_id=cands[0]["metric_id"],
                        data_source_id=cands[0]["data_source_id"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    )
                gen_res = await _prepare_fetch_read(
                    s,
                    prep_args,
                    label="gen_110113000000000003",
                )
                assert gen_res["read"]["point_count"] == 96 and gen_res["read"]["unit"] == "MW"
                print("[7/14] whole-plant generators (张河湾 4台) PASS")

                # 8. Multi-HVDC batch instruction
                _, hvdc_batch = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="直流系统",
                        object_names=["庆东直流", "锦苏直流", "宾金直流"],
                        business_goal="输电功率",
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(hvdc_batch, "multi_hvdc")
                assert hvdc_batch["status"] == "ok"
                assert hvdc_batch["data"]["group_summary"]["resolved_members"] == 3
                assert hvdc_batch["data"]["object_group"]["state"] == "actions_ready"
                h_act = hvdc_batch["provenance"]["next_actions"][0]
                assert h_act["tool"] in (
                    "discover_national_measurements",
                    "prepare_national_measurement_query",
                ), h_act
                if h_act["tool"] == "prepare_national_measurement_query":
                    h_prep_args = h_act["arguments"]
                else:
                    _, dm_hvdc = await _call(s, h_act["tool"], h_act["arguments"])
                    _assert_no_live(dm_hvdc, "dm_hvdc")
                    hcands = dm_hvdc["data"]["candidate_bindings"]
                    assert len(hcands) >= 1
                    h_prep_args = dict(
                        method=hcands[0]["method"],
                        object_ids=hcands[0]["object_ids"],
                        metric_id=hcands[0]["metric_id"],
                        data_source_id=hcands[0]["data_source_id"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    )
                hres = await _prepare_fetch_read(
                    s,
                    h_prep_args,
                    label="multi_hvdc_read",
                    read_limit=400,
                )
                assert hres["read"]["point_count"] >= 96 and hres["read"]["unit"] == "MW"
                print("[8/14] multi-HVDC batch PASS: pt_count=", hres["read"]["point_count"])

                # 9. Multi-metric section instruction
                _, sec_multi = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="断面",
                        object_name="三江断面",
                        business_goals=["断面有功", "有功上限", "有功下限"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(sec_multi, "section_multi")
                assert sec_multi["status"] == "ok" and sec_multi["data"]["window_check"]["state"] == "complete"
                s_actions = sec_multi["provenance"]["next_actions"]
                assert len(s_actions) == 3
                s_inputs = []
                for alias, act in zip(("flow", "upper", "lower"), s_actions, strict=True):
                    r_sec = await _prepare_fetch_read(s, act["arguments"], label=f"section:{alias}")
                    assert r_sec["read"]["point_count"] == 96 and r_sec["read"]["unit"] == "MW"
                    s_inputs.append(dict(alias=alias, job_id=r_sec["job_id"]))
                _, sec_aligned = await _call(
                    s,
                    "analyze_national_measurement_series",
                    dict(
                        inputs=s_inputs,
                        expressions=[dict(name="util_pct", op="ratio", numerator=["flow"], denominator="upper", scale=100)],
                    ),
                )
                _assert_no_live(sec_aligned, "analyze_section")
                assert sec_aligned["status"] == "ok"
                assert sec_aligned["data"]["results"][0]["aligned_valid_count"] == 96
                print("[9/14] multi-metric section (三江断面) PASS: aligned=96")

                # 10. Pumped-storage plant MW + MVar
                _, plant_pq = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="电厂",
                        object_name="张河湾",
                        business_goals=["电厂发电有功功率", "30022002"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(plant_pq, "plant_pq")
                assert plant_pq["status"] == "ok" and plant_pq["data"]["window_check"]["state"] == "complete"
                p_actions = plant_pq["provenance"]["next_actions"]
                assert len(p_actions) == 2
                p_units = []
                for act in p_actions:
                    rp = await _prepare_fetch_read(s, act["arguments"], label="plant_pq_item")
                    assert rp["read"]["point_count"] == 96
                    p_units.append(rp["read"]["unit"])
                assert set(p_units) == {"MW", "MVar"}, p_units
                print("[10/14] pumped-storage plant MW + MVar PASS")

                # 11. Converter MW + MVar
                _, conv_mw = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="换流器",
                        object_name="单元Ⅲ东北侧",
                        business_goals=["网侧有功"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                )
                _assert_no_live(conv_mw, "conv_mw")
                assert conv_mw["status"] == "ok" and conv_mw["data"]["window_check"]["state"] == "complete"
                c_mw_res = await _prepare_fetch_read(s, conv_mw["provenance"]["next_actions"][0]["arguments"], label="conv_mw")
                assert c_mw_res["read"]["point_count"] == 96 and c_mw_res["read"]["unit"] == "MW"
                _, dm_conv_q = await _call(
                    s,
                    "discover_national_measurements",
                    dict(
                        method="ConverterConMeasure",
                        object_ids=["015499010000000002"],
                        metric_id="00002002",
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                        lookup_source=True,
                    ),
                )
                _assert_no_live(dm_conv_q, "dm_conv_q")
                cq_cand = dm_conv_q["data"]["candidate_bindings"][0]
                c_q_res = await _prepare_fetch_read(
                    s,
                    dict(
                        method=cq_cand["method"],
                        object_ids=cq_cand["object_ids"],
                        metric_id=cq_cand["metric_id"],
                        data_source_id=cq_cand["data_source_id"],
                        start_time="2026-12-19T00:00:00+08:00",
                        end_time="2026-12-20T00:00:00+08:00",
                        sample_minutes=15,
                    ),
                    label="conv_q",
                )
                assert c_q_res["read"]["point_count"] == 96 and c_q_res["read"]["unit"] == "MVar"
                print("[11/14] converter MW + MVar PASS")

                # 12. Short-window sampling
                for method, obj, met in [
                    ("HvdcsysConMeasure", "01509901000003", "00002001"),
                    ("SectionConMeasure", "04019901000003", "00002001"),
                    ("ConverterConMeasure", "015499010000000002", "00002002"),
                ]:
                    _, sres = await _call(
                        s,
                        "sample_national_measurement_windows",
                        dict(
                            method=method,
                            object_id=obj,
                            metric_id=met,
                            data_source_id="0021990100",
                            sample_minutes=1,
                            windows=[dict(start_time="2026-12-19T00:00:00+08:00", end_time="2026-12-19T01:00:00+08:00")],
                        ),
                    )
                    _assert_no_live(sres, f"sample_{method}")
                    assert sres["status"] == "ok", sres
                print("[12/14] short-window sampling PASS")

                # 13. Model & structured query chain
                for tbl in (
                    "SG_CON_PWRGRID_B",
                    "SG_CON_HVDCSYS_B",
                    "SG_CON_SECTION_B",
                    "SG_CON_PLANT_B",
                    "SG_CON_CONVERSUBSTATION_B",
                    "SG_CON_CONVERTER_B",
                    "SG_CON_CONNECTIONLINE_B",
                    "SG_DEV_GENERATOR_B",
                ):
                    _, mres = await _call(
                        s, "query_national_model_records", dict(table=tbl, columns=["ID", "NAME"], page_size=5)
                    )
                    _assert_no_live(mres, f"model_{tbl}")
                    assert mres["status"] == "ok" and len(mres["data"]["rows"]) > 0, (tbl, mres)
                for tbl, cols in [
                    ("SG_CON_HVDCSYS_B", ["ID", "NAME"]),
                    ("SG_CON_CONVERSUBSTATION_B", ["ID", "NAME", "PG_ID"]),
                    ("SG_CON_CONNECTIONLINE_B", ["ID", "NAME"]),
                ]:
                    _, pq = await _call(
                        s, "prepare_national_query", dict(table=tbl, columns=cols, page_size=200)
                    )
                    _assert_no_live(pq, f"pq_{tbl}")
                    qjob = pq["data"]["job_id"]
                    _, gq = await _call(s, "get_national_query", dict(job_id=qjob))
                    _assert_no_live(gq, f"gq_{tbl}")
                    _, rq = await _call(s, "read_national_result", dict(job_id=qjob, limit=50))
                    _assert_no_live(rq, f"rq_{tbl}")
                    assert (
                        rq["status"] in ("ok", "partial")
                        and rq["data"]["task"]["state"] == "succeeded"
                        and len(rq["data"]["rows"]) > 0
                    ), (tbl, rq)
                print("[13/14] model + structured query chain PASS")

                # 14. Relative window instruction
                _, rel = await _call(
                    s,
                    "discover_national_bus",
                    dict(
                        object_type="电网",
                        object_name="安徽电网",
                        business_goal="含低压分布式光伏发电电力",
                        relative_window="近一周",
                    ),
                )
                _assert_no_live(rel, "relative_week")
                assert rel["status"] == "ok", rel
                print("[14/14] relative window (近一周) PASS")
                print("ALL 14 OFFLINE ATLAS INSTRUCTION CHECKS PASSED")


if __name__ == "__main__":
    import traceback

    try:
        asyncio.run(main())
    except BaseException:
        traceback.print_exc()
        sys.exit(1)
