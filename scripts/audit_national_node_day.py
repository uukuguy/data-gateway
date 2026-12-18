"""Bounded read-only reconciliation of node day-ahead partitions. Print aggregates only."""
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import sys

from epri_national_dispatch_bus.history_records import DAY_SLOTS, finite_slot, original_rows
from epri_national_dispatch_bus.source import HTTPBridge, query_sql


def audit(call, day):
    def scan(table, columns, where, order, max_pages=1):
        sql = f"SELECT {','.join(columns)} FROM SG_DB:{table} WHERE {where} ORDER BY {order}"
        count = None
        rows = []
        for index in range(1, max_pages+1):
            page = query_sql(call, table, columns, sql, page_size=100, page_index=index,
                             timeout_seconds=20, query_class="history_detail" if max_pages > 1 else "metadata")
            if count is None:
                count = page["reported_count"]
            if count != page["reported_count"] or count > 100*max_pages:
                raise ValueError("Unstable count or scan budget exceeded")
            rows.extend(original_rows(page))
            if not page.get("next_page"):
                if count != len(rows):
                    raise ValueError("Incomplete scan")
                return rows
        raise ValueError("Page limit reached")

    models = Counter(r["ID"] for r in scan("SG_CON_CPSMNODE_B", ["ID"], "1=1", "ID"))
    declared = {code: Counter(r["MEAS_ID"] for r in scan(
        "SG_SYS_MEAS_B", ["OBJ_ID", "MEAS_ID"], f"OBJ_ID='{code}'", "MEAS_ID")
        if r["OBJ_ID"] == code) for code in ("0421", "0416")}
    keys = ["NODE_ID", "DATA_TYPE", "DATASOURCE_ID", "PROLE", "RELATION_AREA"]
    groups = []
    for suffix, dtype in (("CLEARDAM", int), ("NOCLEARDAM", str)):
        table = f"SG_CON_CPSMNODE_F_{suffix}_{day.year}"
        rows = scan(table, [*keys, "PDATE", *DAY_SLOTS], f"PDATE='{day} 00:00:00'", ",".join(keys), 20)
        seen, counts, foreign = set(), Counter(), Counter()
        numeric = 0
        for row in rows:
            identity = tuple(row[k] for k in keys)
            node, mid, source, role, area = identity
            if (identity in seen or models[node] != 1 or row["PDATE"] != str(day)
                    or type(mid) is not dtype or not source or type(role) is not int or type(area) is not int):
                raise ValueError("Ambiguous or invalid node record")
            seen.add(identity)
            if declared["0421"][str(mid)] == 1:
                counts[str(mid)] += 1
                numeric += sum(finite_slot(row[k]) for k in DAY_SLOTS)
            elif declared["0416"][str(mid)] == 1:
                foreign[str(mid)] += 1
            else:
                raise ValueError("Unknown declaration")
        groups.append(set(counts))
        print(json.dumps(dict(partition=suffix, rows=len(rows), node_metrics=len(counts),
                              node_rows=sum(counts.values()), numeric_slots=numeric,
                              excluded_market_metrics=len(foreign), excluded_rows=sum(foreign.values()))))
    print(json.dumps(dict(node_declarations=len(declared["0421"]), distinct=len(set.union(*groups)),
                          shared=len(set.intersection(*groups)))))


if __name__ == "__main__":
    config = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())
    audit(HTTPBridge(config["tool_connections"]["epri-national-dispatch-bus"]).call,
          date.fromisoformat(sys.argv[1]))
