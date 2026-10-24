import json,math
from pathlib import Path
from datetime import datetime
p=Path('docs/validation/real-source-matrix-2026-10-23');checks=[]
def compare(points,stat,label):
 values=[x['value'] for x in points];assert values,label
 above=[x for x in points if x['value']>7500]
 expected={'count':len(values),'mean':math.fsum(values)/len(values),'above_count':len(above),'above_days':len({x['time'][:10] for x in above})}
 for key,value in expected.items():
  ok=math.isclose(stat[key],value,rel_tol=1e-12,abs_tol=1e-8);checks.append({'id':label+'/'+key,'passed':ok});assert ok,(label,key,stat[key],value)
 for key,fun in [('min',min),('max',max)]:
  value=fun(values);first=next(x['time'] for x in points if x['value']==value);ok=stat[key]['value']==value and stat[key]['time']==first;checks.append({'id':label+'/'+key,'passed':ok});assert ok,(label,key)
for oid in ['0101110000','0101990000']:
 for window in ['crossday','crossmonth']:
  raw=json.loads((p/f'{oid}-{window}-raw.json').read_text())['structuredContent'];points=[x for x in raw['data']['points'] if x['valid'] and x['value'] is not None];assert len(points)==120
  for resolution in ['period','hour','day','month']:
   name=f'{oid}-{window}-{resolution}';d=json.loads((p/(name+'.json')).read_text())['structuredContent'];r=d['data'][0]['result'];assert r['provenance']['source_access']['status']=='succeeded'
   data=r['data'];compare(points,data if resolution=='period' else data['summary'],name+'/summary')
   if resolution!='period':
    covered=[]
    for i,b in enumerate(data['points']):
     selected=[x for x in points if datetime.fromisoformat(b['window_start'])<=datetime.fromisoformat(x['time'])<datetime.fromisoformat(b['window_end'])];covered+=selected;compare(selected,b['statistics'],name+f'/bucket{i}')
    assert covered==points,name
(p/'checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2)+'\n');print(len(checks),'independent checks passed')
