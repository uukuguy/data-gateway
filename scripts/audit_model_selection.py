#!/usr/bin/env python3
"""Preview editable model voltage policies on a local snapshot; no source data is modified."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
from data_gateway.database.drivers import quote
from data_gateway.model_selection import load_rules, evaluate


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,default=Path('runtime/sqlite/offline-baseline-20261026'))
    parser.add_argument('--rules',type=Path,default=Path('config/business/model-selection.json'))
    parser.add_argument('--output',type=Path,default=Path('docs/validation/model-selection-2026-10-24/preview.json'))
    args=parser.parse_args();rules=load_rules(args.rules)
    report={'rule_version':rules['version'],'scope':'All imported records in mapped tables; not region-filtered or active-only',
            'source_database_contacted':False,'boundary_and_dependency_overrides_applied':False,
            'computable_model_created':False,'tables':{}}
    with sqlite3.connect((args.snapshot/'metadata.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as metadata, \
         sqlite3.connect((args.snapshot/'data.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as data:
        for kind,binding in rules['bindings'].items():
            row=metadata.execute('SELECT physical_name FROM _dg_tables WHERE source_schema=? AND source_table=? AND imported=1',('SG_DATACENTER',binding['table'])).fetchone()
            if row is None:raise ValueError('Mapped table not imported: '+binding['table'])
            field=binding['voltage_field']
            groups=data.execute('SELECT '+quote(field)+',COUNT(*) FROM '+quote(row[0])+' GROUP BY '+quote(field)).fetchall()
            entry={'source_table':binding['table'],'total_records':sum(n for _,n in groups),'profiles':{}}
            for profile in rules['profiles']:
                counts=Counter();unknown=[]
                for code,count in groups:
                    decision=evaluate(rules,profile,kind,{field:code});counts[decision['decision']]+=count
                    report['rule_sha256']=decision['rule_sha256']
                    if decision['gaps']:unknown.append({'source_code':code,'records':count,'gaps':decision['gaps']})
                entry['profiles'][profile]={'decisions':dict(counts),'unknown_codes':unknown}
            report['tables'][kind]=entry
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
