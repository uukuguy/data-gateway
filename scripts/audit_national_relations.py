"""Audit the active catalog and optionally cross-check one bounded model sample per type.

Run in the trial container. Only aggregates leave the process. No organization rows.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from epri_national_dispatch_bus.directory_projection import CODE_TO_CORE
from epri_national_dispatch_bus.operations import ident, literal
from epri_national_dispatch_bus.source import BridgeError, HTTPBridge, query_sql


def catalog(db, kind):
    sql = """SELECT payload FROM records JOIN targets ON target=key AND generation=active
             WHERE key=?"""
    for (payload,) in db.execute(sql, ("dictionary:" + kind,)):
        item = json.loads(payload)
        yield {k: item["source_codes"].get(k) or v for k, v in item["attributes"].items()}


def inventory(db):
    types = {r["CODE"] for r in catalog(db, "types")}
    metrics = Counter(r["OBJ_ID"] for r in catalog(db, "metrics"))
    bases, owners, fields = defaultdict(set), defaultdict(set), defaultdict(dict)
    totals = Counter(types=len(types), metric_types=len(metrics), metrics=sum(metrics.values()))
    for row in catalog(db, "tables"):
        table, code = row["TABLE_NAME_ENG"], row["OBJECT_CODE"]
        totals["tables"] += 1
        owners[table].add(code)
        if table.endswith("_B") and code in types:
            bases[code].add(table)
    for row in catalog(db, "fields"):
        table, field = row["TABLE_NAME_ENG"], row["PROPERTY_NAME_ENG"]
        totals["fields"] += 1
        if field.endswith("_ID"):
            totals["candidate_fields"] += 1
        if table.endswith("_B"):
            fields[table][field] = row["PROPERTY_NAME_CHN"]
    models = {}
    for code in types:
        choices = bases.get(code, set())
        totals["bases_" + ("none" if not choices else "one" if len(choices) == 1 else "multiple")] += 1
        table = CODE_TO_CORE.get(code, (None,))[0]
        if not table and len(choices) == 1:
            table = next(iter(choices))
        if table in choices and owners[table] == {code}:
            models[code] = table
    return totals, metrics, models, fields


def fetch(call, table, columns, condition, limit):
    sql = f"SELECT {','.join(map(ident, columns))} FROM SG_DB:{ident(table)} WHERE {condition} ORDER BY ID"
    page = query_sql(call, table, columns, sql, page_size=limit, timeout_seconds=20, query_class="model_detail")
    rows = [{k: codes.get(k) or row.get(k) for k in columns}
            for row, codes in zip(page["rows"], page["codes"], strict=True)]
    return rows, page["next_page"] is None and len(rows) == page["reported_count"]


def sample(call, table, fields, size):
    # Ignore administrative, free-form and vendor fields. Prefixes only suggest targets for lookup.
    columns = ["ID"] + sorted(k for k in fields if k.endswith("_ID") and
        not re.search("ORG|COMPANY|DEPT|ASSET|SUPPLIER|DEV_ID|RDF|USER|DCC|LICENSE|OWNER|DISPATCH", k))
    extra = {"SG_CON_CONNECTIONLINE_B": ("PG1", "PG2"), "SG_CON_HVDCSYS_B": ("SEND_PG", "RECEIVE_PG")}
    columns.extend(k for k in extra.get(table, ()) if k in fields)
    rows, complete = fetch(call, table, columns, "1=1", size)
    groups = defaultdict(Counter)
    for row in rows:
        for field in columns[1:]:
            val = str(row[field] or "")
            if re.fullmatch("[0-9]{5,32}", val):
                groups[field, val[:4]][val] += 1
    return dict(rows=len(rows), complete=complete, lengths=dict(Counter(len(str(r["ID"])) for r in rows)),
                columns=len(columns)-1), groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=int, choices=range(1, 51), metavar="1..50")
    args = parser.parse_args()
    cfg = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())["tool_connections"]["epri-national-dispatch-bus"]
    fp = cfg.get("source_fingerprint") or hashlib.sha256(cfg["url"].encode()).hexdigest()
    path = Path(cfg["state_path"]) / "directory-catalog" / (hashlib.sha256(fp.encode()).hexdigest() + ".sqlite3")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        totals, metrics, models, fields = inventory(db)
    print(json.dumps(totals), flush=True)
    if not args.sample:
        return
    call = HTTPBridge(cfg).call
    allowed = {c: t for c, t in models.items() if t.startswith(("SG_CON_", "SG_DEV_")) and "ID" in fields[t]}
    samples, targets = {}, defaultdict(set)
    for code in sorted(set(metrics) | {"0165", "0117", "0419", "1203", "0121"}):
        if code not in allowed:
            print(json.dumps(dict(code=code, state="outside_scope_or_no_id")))
            continue
        try:
            summary, groups = sample(call, allowed[code], fields[allowed[code]], args.sample)
        except BridgeError as exc:
            print(json.dumps(dict(code=code, state=exc.reason)))
            continue
        samples[code] = summary, groups
        for (_, target), values in groups.items():
            if target in allowed:
                targets[target].update(values)
    checked = {}
    for target, values in sorted(targets.items()):
        ordered = sorted(values)
        for offset in range(0, len(ordered), 100):
            batch = ordered[offset:offset+100]
            condition = "ID IN (" + ",".join(map(literal, batch)) + ")"
            try:
                rows, complete = fetch(call, allowed[target], ["ID"], condition, 200)
            except BridgeError:
                continue
            hits = Counter(str(r["ID"]) for r in rows)
            if complete and set(hits) <= set(batch):
                checked.update({(target, val): hits[val] for val in batch})
    for code, (summary, groups) in samples.items():
        edges = []
        for (field, target), values in sorted(groups.items()):
            counts = Counter(checked.get((target, v)) for v in values)
            edges.append(dict(field=field, label=fields[allowed[code]][field],
                              candidate=target if target in models else None, references=sum(values.values()),
                              distinct=len(values), unique=counts[1], absent=counts[0], unchecked=counts[None],
                              duplicate=sum(n for k,n in counts.items() if k and k > 1)))
        print(json.dumps(dict(code=code, **summary, edges=edges), ensure_ascii=False))


if __name__ == "__main__":
    main()
