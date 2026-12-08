"""Account for each captured metric without inferring cross-source equivalence."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3


from data_gateway.dictionary_preflight import national_preflight, preflight_route


def audit(index, source="dameng"):
    evidence_by_code = defaultdict(list)
    with sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        for case, payload in database.execute("SELECT case_id, payload FROM business_evidence ORDER BY case_id"):
            for code in json.loads(payload)["metric_mentions"]:
                evidence_by_code[code].append(case)
        if source == "national":
            manifest = database.execute("SELECT payload FROM national_manifest").fetchone()
            if manifest is None:
                raise ValueError("A captured national directory is required")
            instance = json.loads(manifest[0])["instance"]
            methods, declared_scopes = national_preflight(database)
            for page, position, payload, codes in database.execute(
                "SELECT page,position,attributes,source_codes FROM national_entries "
                "WHERE kind='metrics' ORDER BY page,position"
            ):
                declaration, raw_codes = json.loads(payload), json.loads(codes)
                metric_id = raw_codes.get("MEAS_ID") or declaration["MEAS_ID"]
                object_code = raw_codes.get("OBJ_ID") or declaration["OBJ_ID"]
                table = raw_codes.get("TABLE_NAME_ENG") or declaration["TABLE_NAME_ENG"]
                cases = evidence_by_code.get(metric_id, [])
                gap_reason, action = preflight_route(metric_id, object_code, table, methods, declared_scopes)
                yield {
                    "revision": revision, "instance": instance, "page": page, "position": position,
                    "declaration": declaration, "source_codes": raw_codes,
                    "historical_case_code_matches": cases, "binding_status": "unverified",
                    "gap": gap_reason, "native_preflight": action,
                }
            return
        for schema, payload in database.execute("""
            SELECT schema, attributes FROM physical WHERE kind='metric_declarations'
            ORDER BY schema, json_extract(attributes, '$.OBJ_ID'),
                     json_extract(attributes, '$.MEAS_ID'), rowid
        """):
            declaration = json.loads(payload)
            metric_id = declaration["MEAS_ID"]
            cases = evidence_by_code.get(metric_id, [])
            yield {
                "revision": revision,
                "schema": schema,
                "declaration": declaration,
                "historical_case_code_matches": cases,
                "binding_status": "unverified",
                "gap": ("cross_source_equivalence_unverified" if cases
                        else "no_historical_case_code_match"),
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", choices=("dameng", "national"), default="dameng")
    args = parser.parse_args()
    counts = Counter()
    with args.output.open("w", encoding="utf-8") as stream:
        for row in audit(args.index, args.source):
            counts[row["gap"]] += 1
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(counts))
