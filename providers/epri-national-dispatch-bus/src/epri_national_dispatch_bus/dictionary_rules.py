"""National provider metric route declarations and bounded historical bindings."""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

NATIONAL_QUERY = "prepare_national_query"
VERIFIED_PARTITIONS = {2026: "SG_CON_PWRGRID_H1_MEA_2026"}
HISTORICAL_GRID = VERIFIED_PARTITIONS[2026]
METRIC_BINDINGS = (
    ("13052001", "接入电网口径风电电力", ("吉林风电", "风电实际", "接入电网口径风电实际出力", "吉林电网接入电网口径风电实际出力"),
     "grid", HISTORICAL_GRID, "historical_sample_verified", "S06：吉林、浙江 2026 年样本"),
    ("12022026", "调度口径新能源受阻电力", ("新能源受阻电力",),
     "grid", HISTORICAL_GRID, "historical_sample_verified", "local-dev 抽蓄分析：浙江、江苏、山西样本"),
    ("13662006", "火电（燃煤）负载率", ("火电负载率", "燃煤负载率"),
     "grid", HISTORICAL_GRID, "multiple_series_unresolved", "local-dev 抽蓄分析：山西双序列，部分值超过 1"),
    ("00002026", "受阻电力", ("省网受阻电力",),
     "grid", None, "binding_unverified", "指标目录未给出适用表"),
    ("00002026", "断面受阻电力", ("断面受阻电力",),
     "section", "SG_CON_SECTION_B", "declaration_only", "达梦字典声明，时序路径待核验"),
)


def verified_grid_codes():
    return {code for code, _, _, scope, table, state, _ in METRIC_BINDINGS
            if scope == "grid" and table == HISTORICAL_GRID and state == "historical_sample_verified"}


def find_metric_bindings(query, visible_tools):
    if NATIONAL_QUERY not in visible_tools:
        return []
    query = query.strip().casefold()
    if not query:
        return []
    terms = query.split()
    rows = []
    for code, label, aliases, scope, table, status, evidence in METRIC_BINDINGS:
        names = (code, label, *aliases)
        if all(any(term in value.casefold() for value in names) for term in terms):
            rows.append({
                "code": code, "label": label, "object_scope": scope, "table": table,
                "status": status, "evidence": evidence,
                "tool": NATIONAL_QUERY if status in {
                    "historical_sample_verified", "multiple_series_unresolved",
                } else None,
                "resolution": {
                    "tool": "resolve_gateway_metric_query",
                    "arguments": {"metric_id": code},
                    "requires": ["object_id", "source_id", "start_time", "end_time"],
                    "metric_field": "MEAS_TYPE",
                    "metric_value": code,
                    "instruction": "固定使用此指标原码生成查询参数；源显示值和物理量分类码不能替换它。",
                } if code in verified_grid_codes() else None,
            })
    return rows



def historical_metric_arguments(metric_id, object_id, source_id, start_time, end_time):
    if metric_id not in verified_grid_codes():
        raise ValueError("No verified wide-table route for this metric")
    if not all(re.fullmatch(r"[0-9]{10}", code) for code in (object_id, source_id)):
        raise ValueError("Explicit grid and data source codes are required")
    start, end = map(datetime.fromisoformat, (start_time, end_time))
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("The requested timestamps must include time zones")
    china = ZoneInfo("Asia/Shanghai")
    start, end = start.astimezone(china), end.astimezone(china)
    partition = VERIFIED_PARTITIONS.get(start.year)
    if (partition is None or end > datetime(start.year + 1, 1, 1, tzinfo=china)
            or not timedelta(0) < end - start <= timedelta(days=1)
            or any(t.minute or t.second or t.microsecond for t in (start, end))):
        raise ValueError("Use an hour-aligned window of at most one day in a verified partition")
    filters = [
        {"field": field, "op": op, "value": value}
        for field, op, value in (
            ("ID", "eq", object_id), ("DATASOURCE_ID", "eq", source_id),
            ("MEAS_TYPE", "eq", metric_id), ("CREATE_TIME", "gte", start.isoformat(sep=" ")[:19]),
            ("CREATE_TIME", "lt", end.isoformat(sep=" ")[:19]),
        )
    ]
    return {"table": partition, "columns": ["ID", "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE",
            *(f"V{minute:02}" for minute in range(60))], "filters": filters,
            "page_size": 200, "max_source_calls": 10}




def prepare_national_dictionary(object_type, province_only=False):
    from .business_navigation import OBJECTS

    aliases = {"grid": "电网", "plant": "电厂", "substation": "变电站", "section": "断面",
               "dc": "直流系统", "converter": "换流器", "generator": "发电机", "line": "交流线路",
               "busbar": "母线", "winding": "变压器绕组"}
    label = aliases.get(object_type, object_type)
    if label not in OBJECTS:
        raise ValueError("请选择受支持的国调对象类型")
    domain, table, _ = OBJECTS[label]
    columns = ["ID", "NAME"] + {"电网": ["PARENT_ID", "LEVEL"], "变电站": ["PG_ID", "REGION"]}.get(label, [])
    if province_only and table != "SG_CON_PWRGRID_B":
        raise ValueError("省级电网清单需要电网对象目录")
    arguments = {"domain": domain, "table": table, "columns": columns, "page_index": 1, "page_size": 100}
    if province_only:
        arguments["filters"] = {"LEVEL": "1003"}
    return {"reads": [{"tool": "query_national_model_records", "arguments": arguments}], "issues": []}
