"""Source-defined CATEGORY → object type → tables; independent of model bindings."""
import json
from collections import Counter
from .directory_catalog import iso
from .source import query_sql,BridgeError
LABELS={'ACC': '运行事件', 'ACPRO': '保护与安自装置', 'APP': '调度业务与技术管理', 'AUT': '自动化设备与软件', 'COM': '气象水文与公共信息', 'CON': '电网与厂站对象', 'DA': '配电自动化终端', 'DCPRO': '直流保护与测量装置', 'DEPRO': '保护缺陷与部件状态', 'DEV': '发电与输变配电设备', 'EVN': '考核与检修业务', 'HVDC': '直流控制保护设备', 'HZ': '汇总信息', 'ORG': '电力组织与市场主体', 'PRT': '继电保护设备', 'PSR': '业务指标信息', 'R': '对象关联关系', 'RPT': '运行报表', 'SCS': '安全稳定控制', 'SPT': '备品备件与仓储', 'SSD': '智能变电站与监测装置', 'SYS': '系统基础信息', 'TCALM': '通信告警', 'TCCON': '通信网络与系统', 'TCDEV': '通信线路与设备', 'TCPERF': '通信性能', 'TMS': '通信资源'}

def group_types(rows,counts,counts_complete):
 groups={}
 for row in rows:
  category=str(row.get('CATEGORY') or 'UNCLASSIFIED');code=str(row['CODE']);name=str(row.get('NAME_CHN') or row.get('NAME_ENG') or code)
  group=groups.setdefault(category,{'category':category,'name':LABELS.get(category,'待确认业务分类'),'label_basis':'source CATEGORY code; Chinese category label supplied by gateway','types':[]})
  group['types'].append({'object_code':code,'name':name,'name_eng':row.get('NAME_ENG'),'table_count':counts.get(code,0) if counts_complete else counts.get(code)})
 for g in groups.values():g['types'].sort(key=lambda t:t['name'])
 return sorted(groups.values(),key=lambda g:g['category'])

def taxonomy(catalog,can_access,refresh=False):
 now=catalog.clock();path=catalog.path.with_suffix('.taxonomy.json');saved=None
 try:saved=json.loads(path.read_text())
 except (OSError,ValueError):pass
 if saved and saved.get('source_fingerprint')!=catalog.bus.fingerprint:saved=None
 if saved and not refresh and (not can_access() or 0<=now-saved['at']<300):
  return {**saved,'read_from':'taxonomy_cache','source_accessed':False,'freshness':'fresh' if 0<=now-saved['at']<300 else 'stale'}
 types=[];complete=False;read_paths=set();accessed=False
 for page in range(1,11):
  data=catalog.directory('types',page_index=page,limit=200,refresh=refresh,allow_source=can_access())
  types.extend(data['rows']);accessed|=data.get('source_accessed',False);read_paths.add(data.get('read_from','unknown'))
  if data['next_page'] is None:complete=True;break
 counts=Counter();counts_complete=False
 with catalog.db() as db:
  state=db.execute("SELECT active,updated FROM targets WHERE key='dictionary:tables'").fetchone()
  if state and state['active'] and state['updated'] is not None and 0<=now-state['updated']<catalog.interval('dictionary:tables'):
   for row in db.execute("SELECT json_extract(payload,'$.attributes.OBJECT_CODE') AS code,count(*) AS n FROM records WHERE target='dictionary:tables' AND generation=? GROUP BY code",(state['active'],)):counts[str(row['code'])]=row['n']
   counts_complete=True;read_paths.add('local_index')
 if not counts_complete and can_access():
  sql='SELECT OBJECT_CODE,COUNT(*) AS TABLE_COUNT FROM SG_DB:SG_META_TABLE GROUP BY OBJECT_CODE ORDER BY OBJECT_CODE'
  for page in range(1,11):
   d=query_sql(catalog.bus.call,'SG_META_TABLE',['OBJECT_CODE','TABLE_COUNT'],sql,page_index=page,page_size=200)
   accessed=True;read_paths.add('source')
   for r in d['rows']:counts[str(r['OBJECT_CODE'])]=int(r['TABLE_COUNT'])
   if d['next_page'] is None:counts_complete=True;break
 result={'source_fingerprint':catalog.bus.fingerprint,'groups':group_types(types,counts,counts_complete),'types_complete':complete,'table_counts_complete':counts_complete,
         'type_count':len(types),'table_count':sum(counts.values()) if counts_complete else None,'source_accessed':accessed,'read_from':'+'.join(sorted(read_paths)),
         'at':now,'checked_at':iso(now),'max_age_seconds':300,'freshness':'fresh','basis':'SG_META_OBJECT.CATEGORY/CODE and SG_META_TABLE.OBJECT_CODE; independent of configured model bindings',
         'scope':'源目录分类与表数量，不是业务值覆盖或接口权限证明。ORG类型可看元数据，不代表组织模型获授权。'}
 # An incomplete/failed refresh never replaces a complete taxonomy snapshot.
 if complete and counts_complete:
  tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(result,ensure_ascii=False));tmp.chmod(0o600);tmp.replace(path)
 return result
