"""Reconcile each national object, table and field declaration with the standard."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
import re

KINDS = {
    "types": ("object_type", "CODE", None, "NAME_CHN"),
    "tables": ("table", "TABLE_NAME_ENG", "OBJECT_CODE", "TABLE_NAME_CHN"),
    "fields": ("field", "PROPERTY_NAME_ENG", "TABLE_NAME_ENG", "PROPERTY_NAME_CHN"),
}


def year_family(scope):
    if not isinstance(scope, str):
        return None
    match = re.fullmatch(r"([A-Z][A-Z0-9_]+)_(?:19|20)[0-9]{2}", scope)
    return match[1] if match else None


def compare(index):
    declarations = defaultdict(list)
    year_variants = defaultdict(list)
    with sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        manifest = database.execute("SELECT payload FROM national_manifest").fetchone()
        if not manifest:
            raise ValueError("National snapshot unavailable")
        instance = json.loads(manifest[0])["instance"]["instance_id"]
        for kind, scope, code, label, raw, source, table, row in database.execute(
            "SELECT kind,scope,code,label,attributes,source,table_number,row_number FROM entries "
            "WHERE kind IN ('object_type','table','field') ORDER BY source,table_number,row_number"
        ):
            record = {
                "scope": scope, "label": label, "declared_type": json.loads(raw).get("数据类型"),
                "source": source, "table": table, "row": row,
            }
            declarations[kind, code].append(record)
            family = year_family(scope) if kind == "field" else None
            if family:
                year_variants[code, family].append(record)
        for kind, page, position, attrs, source_codes in database.execute(
            "SELECT kind,page,position,attributes,source_codes FROM national_entries "
            "WHERE kind IN ('fields','tables','types') ORDER BY kind,page,position"
        ):
            entry_kind, id_field, scope_field, label_field = KINDS[kind]
            actual, codes = json.loads(attrs), json.loads(source_codes)
            code = codes.get(id_field) or actual.get(id_field)
            scope = (codes.get(scope_field) or actual.get(scope_field)) if scope_field else None
            candidates = declarations.get((entry_kind, code), []) if code else []
            matches = [row for row in candidates if row["scope"] == scope]
            family = year_family(scope) if kind == "fields" and not matches else None
            variants = year_variants.get((code, family), [])
            status = ("same_scope_code_matched" if matches
                      else "same_year_family_candidate" if variants
                      else "same_code_scope_differs" if candidates
                      else "code_not_in_standard" if code else "source_code_unavailable")
            label = actual.get(label_field)
            declared_type = actual.get("DATA_TYPE")
            yield {
                "revision": revision, "national_instance_id": instance, "kind": kind,
                "page": page, "position": position, "code": code, "scope": scope,
                "label": label, "declared_type": declared_type,
                "status": status, "standard_same_scope": matches,
                "standard_year_family_candidates": variants,
                "standard_other_scope_count": len(candidates) - len(matches),
                "label_exact_match": any(row["label"] == label for row in matches) if matches and label else None,
                "type_spelling_match": any(row["declared_type"] == declared_type for row in matches)
                                       if matches and declared_type else None,
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    counts = {kind: Counter() for kind in KINDS}
    with args.output.open("w", encoding="utf-8") as stream:
        for row in compare(args.index):
            counts[row["kind"]][row["status"]] += 1
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(counts, ensure_ascii=False))
