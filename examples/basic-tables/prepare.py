"""Create an entirely synthetic, disposable table-provider example."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from data_gateway.basic_table_toolset import manifest
from data_gateway.service import Gateway

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
root=args.output.resolve()
root.mkdir(parents=True,exist_ok=False)
with sqlite3.connect(root/'synthetic.db') as db:
    db.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
    db.executemany('INSERT INTO SYN_GRID VALUES (?,?)',[(f'SYN-{n}',f'合成示例电网{n}') for n in range(1,4)])
    db.execute('CREATE TABLE SYN_LOAD(GRID_ID TEXT, OBSERVED_AT TEXT, LOAD_MW REAL, PRIMARY KEY(GRID_ID,OBSERVED_AT))')
    start=datetime(2026,7,1,tzinfo=timezone(timedelta(hours=8)))
    db.executemany('INSERT INTO SYN_LOAD VALUES (?,?,?)',[(f'SYN-{n}',(start+timedelta(minutes=15*i)).isoformat(),round(100*n+i%24*2.5,2)) for n in range(1,4) for i in range(96)])
source={'limits':{'cache_path':None},'data_environment':'synthetic','data_backend':'database',
        'database':{'driver':'sqlite','data_path':'synthetic.db','schemas':['main'],'source_id':'synthetic-table-example','origin':'synthetic'},
        'toolset_sources':['python:data_gateway.basic_table_toolset:load']}
(root/'native.json').write_text(json.dumps(source,ensure_ascii=False,indent=2)+'\n')
gateway=Gateway.from_file(root/'native.json')
(root/'mcp-tools.json').write_text(json.dumps(manifest(gateway,'table_provider'),ensure_ascii=False,indent=2)+'\n')
external={'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':['mcp-tools.json'],
          'tool_connections':{'table_provider':{'kind':'mcp','environment_id':'synthetic','url':'http://127.0.0.1:18009/mcp','timeout_seconds':30}}}
(root/'external.json').write_text(json.dumps(external,ensure_ascii=False,indent=2)+'\n')
print('Created synthetic example: 3 grids, 288 load rows; native.json and external.json ready.')
