"""Check market-to-node mapping evidence using bounded, read-only metadata queries."""
import json
import os
from pathlib import Path

from epri_national_dispatch_bus.operations import literal
from epri_national_dispatch_bus.source import HTTPBridge, query_sql


def main():
    config = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())
    call = HTTPBridge(config["tool_connections"]["epri-national-dispatch-bus"]).call

    def fetch(table, columns, condition, order):
        sql = f"SELECT {','.join(columns)} FROM SG_DB:{table} WHERE {condition} ORDER BY {order}"
        page = query_sql(call, table, columns, sql, page_size=200, timeout_seconds=20,
                         query_class="model_detail" if table == "SG_CON_CPSMNODE_B" else "metadata")
        if page["next_page"] or page["reported_count"] != len(page["rows"]):
            raise ValueError(f"Cannot conclude from a partial page of {table}")
        return [{k: c.get(k) or r.get(k) for k in columns}
                for r, c in zip(page["rows"], page["codes"], strict=True)]

    market = fetch("SG_SYS_MEAS_B", ["OBJ_ID", "MEAS_ID"], "OBJ_ID='0416'", "MEAS_ID")
    ids = {r["MEAS_ID"] for r in market if r["OBJ_ID"] == "0416"}
    if not ids or None in ids or len(ids) != len(market) or len(ids) > 100:
        raise ValueError("Review market declarations before checking mappings")
    columns = ["DCLOUD_MEAS_ID", "DCLOUD_OBJ_ID", "DCLOUD_TABLE_NAME"]
    control = fetch("SG_SYS_MEAS_C", columns, "DCLOUD_MEAS_ID='51032001'", "DCLOUD_OBJ_ID")
    if not any(r["DCLOUD_OBJ_ID"] == "0101" and r["DCLOUD_MEAS_ID"] == "51032001" for r in control):
        raise ValueError("Positive mapping control unavailable")
    by_metric = fetch("SG_SYS_MEAS_C", columns, "DCLOUD_MEAS_ID IN (" +
                      ",".join(map(literal, sorted(ids))) + ")", "DCLOUD_OBJ_ID,DCLOUD_MEAS_ID")
    by_type = fetch("SG_SYS_MEAS_C", columns, "DCLOUD_OBJ_ID IN ('0416','0421','0429','0430')",
                    "DCLOUD_OBJ_ID,DCLOUD_MEAS_ID")
    nodes = fetch("SG_CON_CPSMNODE_B", ["ID", "REGION_ID"], "1=1", "ID")
    print(json.dumps(dict(market_declarations=len(ids), control_rows=len(control),
                          mappings_by_metric=len(by_metric), mappings_by_type=len(by_type),
                          nodes=len(nodes), populated_region_ids=sum(
                              r["REGION_ID"] not in (None, "") for r in nodes))))


if __name__ == "__main__":
    main()
