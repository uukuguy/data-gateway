#!/usr/bin/env python3
"""Audit frozen record references and source coverage without querying live data."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import sqlite3


def main(args):
    evidence=json.loads(args.report.read_text());assert evidence['status']=='passed'
    view=evidence['view'];path=args.cache/'electrical'/(view['view_ref'].split('.')[0]+'.sqlite')
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as c:
        issues=dict(c.execute("SELECT json_extract(payload,'$.code'), COUNT(*) FROM records WHERE stream='issues' GROUP BY 1"))
        kinds=dict(c.execute("SELECT json_extract(payload,'$.kind'), COUNT(*) FROM records WHERE stream='devices' GROUP BY 1"))
        missing={}
        for origin,field,target in [('connections','port_id','ports'),('connections','connectivity_node_id','connectivity_nodes'),('ports','device_id','devices')]:
            missing[origin+'.'+field]=c.execute("SELECT COUNT(*) FROM records r LEFT JOIN records t ON t.stream=? AND t.id=json_extract(r.payload,?) WHERE r.stream=? AND t.id IS NULL",(target,'$.'+field,origin)).fetchone()[0]
        assert not any(missing.values()),missing
    with gzip.open(args.cache/'source-captures'/(view['source_cache']['capture_ref']+'.json.gz'),'rt') as handle:model=json.load(handle)
    voltage=Counter(str(row.get('VOLTAGE_TYPE')) for rows in model['source_records']['equipment'].values() for row in rows)
    result={'status':'passed_reference_closure','model_revision':view['model_revision'],'scope':model['scope'],
            'source_counts':model['counts'],'selection':model['selection'],'device_kinds':kinds,'voltage_codes':dict(voltage),
            'issues':issues,'dangling_references':missing,'overview_coverage':view['overview_coverage'],'quality':model['quality']}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(model['scope']['name'],kinds,issues)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['cache','report','output']:parser.add_argument('--'+name,type=Path,required=True)
    main(parser.parse_args())
