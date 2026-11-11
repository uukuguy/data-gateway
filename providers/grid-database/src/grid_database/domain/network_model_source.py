"""Source-node models. Unknown electrical state and units never become engine defaults."""
from collections import Counter, defaultdict
import hashlib
import json
import time

from grid_database.database.drivers import quote
from data_gateway.source_errors import SourceError
from data_gateway.model_selection import load_rules
from .region_members import RegionMembers
from .regions import resolve_region_scope, default_selection_profile

VERSION = 'source-node-model-v8'
from .model_source_tables import EQUIPMENT


class ModelSource:
    def __init__(self, backend, rules_path, schema='SG_DATACENTER', max_rows=500000, timeout=600, progress=None):
        self.backend, self.schema = backend, schema
        self.rules = load_rules(rules_path)
        self.max_rows, self.timeout = max_rows, timeout
        self.progress = progress

    def report(self, stage, **details):
        if self.progress:
            self.progress(stage, **details)

    def table(self, name):
        return self.backend._table(self.schema+'.'+name)

    def rows(self, name, field=None, values=None, optional=False):
        started = time.monotonic()
        self.report('extracting_source', event='table_start', table=name, field=field, rows=0)
        try:
            table = self.table(name)
        except ValueError:
            if optional: return None
            raise SourceError('model_source_missing', 'Required source table missing: '+name)
        if not table.available:
            raise SourceError('source_not_connected', 'Model table not readable: '+name)
        description = self.backend.describe_table(table.key)
        columns = {x['name'] for x in description['columns']}
        if 'ID' not in columns or field is not None and field not in columns:
            raise SourceError('model_schema_unsupported', 'Required source identity/filter field missing: '+name)
        output = []
        batches = [None] if field is None else [list(values)[i:i+300] for i in range(0,len(values),300)]
        for batch in batches:
            last = None
            while True:
                if time.monotonic() > self.deadline:
                    raise SourceError('model_build_timeout','Source model scan exceeded time budget')
                # Bound sparse voltage/station predicates by an indexed ID window. A matching-row
                # LIMIT alone can scan millions of low-voltage records before returning.
                window = None
                if field in {'VOLTAGE_TYPE', 'ST_ID'}:
                    keys_sql = 'SELECT "ID" FROM '+table.physical
                    keys_bound = []
                    if last is not None:
                        keys_sql += ' WHERE "ID" > ?'; keys_bound.append(last)
                    keys_sql += ' ORDER BY "ID"'
                    keys_sql, keys_bound = self.backend.driver.page(keys_sql, keys_bound, 50000, 0)
                    with self.backend.driver.session() as session:
                        window = session.read(keys_sql, keys_bound, 50000)
                    if not window:
                        break
                conditions, bound = [], []
                if batch is not None:
                    conditions.append(quote(field)+' IN ('+','.join('?' for _ in batch)+')')
                    bound.extend(batch)
                if last is not None:
                    conditions.append('"ID" > ?'); bound.append(last)
                if window is not None:
                    conditions.append('"ID" <= ?'); bound.append(window[-1]['ID'])
                sql = 'SELECT * FROM '+table.physical
                if conditions:sql += ' WHERE '+' AND '.join(conditions)
                sql += ' ORDER BY "ID"'
                sql,bound = self.backend.driver.page(sql,bound,5000,0)
                try:
                    with self.backend.driver.session() as session:
                        rows = session.read(sql,bound,5000)
                except SourceError as exc:
                    if exc.reason == 'query_timeout':
                        raise SourceError(exc.reason, 'Model source read timed out: '+name+'; filter field '+str(field)+'; narrow the selection or check source indexes') from exc
                    raise
                output.extend(rows)
                self.report('extracting_source', event='page', table=name, field=field,
                            rows=len(output), seconds=time.monotonic()-started)
                if len(output)>self.max_rows:
                    raise SourceError('model_row_budget','Model source table exceeds row budget: '+name)
                # Dense windows advance by the last returned full record; sparse windows
                # advance across all inspected keys, including windows with zero matches.
                progress = window if window is not None and len(rows)<5000 else rows
                progress_limit = 50000 if progress is window else 5000
                if not progress or len(progress)<progress_limit:break
                if progress[-1]['ID'] == last:raise SourceError('model_identity_ambiguous','Unstable model ordering')
                last = progress[-1]['ID']
        ids = [r['ID'] for r in output]
        if any(not isinstance(x,str) or not x for x in ids) or len(set(ids))!=len(ids):
            raise SourceError('model_identity_ambiguous','Duplicate or missing source identity: '+name)
        self.report('extracting_source', event='table_complete', table=name, field=field,
                    rows=len(output), seconds=time.monotonic()-started)
        return output

    def extract(self, scope_id, selection_profile=None, boundary_policy='retain_external_stub', min_ac_kv=None, station_id=None):
        read_started_at = time.time()
        self.deadline = time.monotonic()+self.timeout
        identity = self.backend.driver.cache_identity()
        explicit = isinstance(scope_id, dict)
        definition = None if explicit else resolve_region_scope(scope_id)
        profile = selection_profile or ('provincial' if explicit else default_selection_profile(definition['scope_id']))
        if profile not in self.rules['profiles']:raise ValueError('Unknown selection profile')
        threshold = self.rules['profiles'][profile]['min_ac_kv']
        if min_ac_kv is not None:
            import math
            if type(min_ac_kv) not in {int,float} or not math.isfinite(min_ac_kv) or not 0<=min_ac_kv<=2000:raise ValueError('min_ac_kv must be 0..2000')
            threshold=min_ac_kv
        codes = [k for k,v in self.rules['ac_voltage_codes'].items() if v>=threshold]
        region = RegionMembers(self.backend,self.schema,timeout=self.timeout)
        self.report('resolving_scope')
        page = region.query(scope_id,limit=500)
        definition = page['definition']
        grid_members = list(page['members'])
        member_ids = {m['object_ref']['object_id'] for m in page['members']}
        while page['next_offset'] is not None:
            page = region.query(scope_id,limit=500,offset=page['next_offset'],expected_scope_ref=page['scope_ref'])
            grid_members.extend(page['members'])
            member_ids.update(m['object_ref']['object_id'] for m in page['members'])
        stations = []
        for name,field in [('SG_CON_SUBSTATION_B','PG_ID'),('SG_CON_PLANT_B','CONNECTIVE_PG_ID')]:
            stations.extend(dict(r,source_table=name) for r in (self.rows(name, field, sorted(member_ids)) if explicit else self.rows(name)) if r.get(field) in member_ids)
        if station_id is not None:
            stations=[r for r in stations if r['ID']==station_id]
            if not stations:raise ValueError('Selected station is outside the resolved scope')
        station_ids = {r['ID'] for r in stations}
        if len(station_ids)!=len(stations):raise SourceError('station_identity_ambiguous','Station domains share an identifier')
        # Large scopes scan each voltage selection once instead of once per station batch.
        # Ownership is still filtered by exact station IDs before publication.
        filter_by_station = station_id is not None or (explicit and len(station_ids) <= 1000)
        if filter_by_station:
            candidates = {r['ID']: r for field in ('START_ST_ID', 'END_ST_ID')
                          for r in self.rows('SG_DEV_ACLINE_B', field, sorted(station_ids))}
            lines = [r for r in candidates.values() if str(r.get('VOLTAGE_TYPE')) in codes]
        else:
            lines = [r for r in self.rows('SG_DEV_ACLINE_B','VOLTAGE_TYPE',codes)
                     if r.get('START_ST_ID') in station_ids or r.get('END_ST_ID') in station_ids]
        boundary = [r for r in lines if r.get('START_ST_ID') not in station_ids or r.get('END_ST_ID') not in station_ids]
        excluded = []
        if boundary_policy=='internal_only':
            excluded.extend({'kind':'line','id':r['ID'],'reason':'explicit_internal_only_boundary'} for r in boundary)
            lines = [r for r in lines if r not in boundary]
        ends = self.rows('SG_DEV_ACLINEEND_B','LINE_ID',[r['ID'] for r in lines])
        equipment, missing = {}, []
        for kind,name in EQUIPMENT.items():
            try:fields={c['name'] for c in self.backend.describe_table(self.table(name).key)['columns']}
            except ValueError:
                equipment[kind]=[];missing.append(name);continue
            if 'VOLTAGE_TYPE' not in fields:
                equipment[kind]=[];missing.append(name+':VOLTAGE_TYPE');continue
            equipment[kind] = ([r for r in self.rows(name,'ST_ID',sorted(station_ids)) if str(r.get('VOLTAGE_TYPE')) in codes]
                               if filter_by_station else
                               [r for r in self.rows(name,'VOLTAGE_TYPE',codes) if r.get('ST_ID') in station_ids])
        # Fetch all windings of selected transformers; retain lower-voltage dependencies explicitly.
        if equipment['transformers']:
            equipment['windings'] = self.rows('SG_DEV_TRANSFMWD_B','TRANSFM_ID',[r['ID'] for r in equipment['transformers']])
        parameters={}
        for table,ids in [('SG_DEV_ACLINE_P',[r['ID'] for r in lines]),
                          ('SG_DEV_PWRTRANSFM_P_EXTEND',[r['ID'] for r in equipment['transformers']]),
                          ('SG_DEV_PWRTRANSFM_P_THRWINDING',[r['ID'] for r in equipment['transformers']])]:
            rows=self.rows(table,'ID',ids,optional=True)
            parameters[table]=rows
        line_parameters={r['ID']:r for r in parameters.get('SG_DEV_ACLINE_P') or []}
        all_ids = list(dict.fromkeys([r['ID'] for r in ends]+[r['ID'] for rows in equipment.values() for r in rows]))
        topology = self.rows('SG_CON_PWRGRID_R_TOPO','ID',all_ids)
        links = {r['ID']:r for r in topology}
        def node_ids(identifier):
            link = links.get(identifier,{})
            return sorted({str(link[f]) for f in ['FIRST_NODE_ID','SECOND_NODE_ID']
                           if link.get(f) and set(str(link[f]))!={'0'}})
        needed = sorted({node for identifier in all_ids for node in node_ids(identifier)})
        nodes = self.rows('SG_CON_PWRGRID_P_NODE','ID',needed)
        existing = {r['ID'] for r in nodes}
        voltages = defaultdict(set)
        ends_by_line = defaultdict(list)
        for end in ends:ends_by_line[end['LINE_ID']].append(end)
        for r in lines:
            for end in ends_by_line[r['ID']]:
                for n in node_ids(end['ID']):voltages[n].add(self.rules['ac_voltage_codes'][str(r['VOLTAGE_TYPE'])])
        for rows in equipment.values():
            for r in rows:
                kv = self.rules['ac_voltage_codes'].get(str(r.get('VOLTAGE_TYPE')))
                if kv is not None:
                    for n in node_ids(r['ID']):voltages[n].add(kv)
        buses = [{'id':r['ID'],'vn_kv':next(iter(voltages[r['ID']])),'source':r}
                 for r in nodes if len(voltages[r['ID']])==1]
        valid = {r['id'] for r in buses}
        by_line = defaultdict(list)
        for end in ends:by_line[end['LINE_ID']].append(end)
        export_lines = []
        for line in lines:
            terminal = by_line[line['ID']]
            ns = [node_ids(e['ID']) for e in terminal]
            consistent = (len(terminal)==2 and all(len(n)==1 and n[0] in valid for n in ns)
                          and {e.get('ST_ID') for e in terminal}=={line.get('START_ST_ID'),line.get('END_ST_ID')})
            if not consistent:
                excluded.append({'kind':'line','id':line['ID'],'reason':'line_connection_incomplete'});continue
            if ns[0][0]==ns[1][0]:
                excluded.append({'kind':'line','id':line['ID'],'reason':'line_same_node'});continue
            export_lines.append({'id':line['ID'],'name':line['NAME'],'from_node':ns[0][0],'to_node':ns[1][0],
                                 'source':line,'terminals':terminal,'parameters_verified':False,
                                 'electrical_parameters':line_parameters.get(line['ID'],{})})
        reasons = ['line_parameters_unverified','switch_positions_unverified','injections_unverified',
                   'electrical_bus_reduction_not_performed','equipment_engine_mapping_incomplete']
        if any(r['reason']=='line_connection_incomplete' for r in excluded):reasons.append('line_connection_incomplete')
        if set(needed)-existing:reasons.append('connection_nodes_missing')
        if missing:reasons.append('equipment_source_missing')
        for kind,rows in equipment.items():
            excluded.extend({'kind':kind,'id':r['ID'],'reason':'state_or_electrical_parameters_unverified'} for r in rows)
        if identity!=self.backend.driver.cache_identity():raise SourceError('model_source_changed','Source changed during model build')
        quality = {'power_flow_ready':False,'historical_state_verified':False,'switch_positions_verified':False,
                   'electrical_bus_reduction_performed':False,'regional_model_complete':False,
                   'representation':'source_node_topology','blocking_reasons':reasons,
                   'missing_tables':missing,'missing_node_count':len(set(needed)-existing),
                   'excluded_by_reason':dict(Counter(r['reason'] for r in excluded)),
                   'parameter_policy':'Unknown parameters: pandapower NaN; PyPSA Infinity invalid sentinel (SDK replaces NaN with defaults). Lines disabled for calculation',
                   'scope_note':('Explicit standalone cut: external lines excluded; not an equivalent of the interconnected grid' if boundary_policy=='internal_only' else 'Voltage-filtered source topology; not an electrical equivalent or a validated operating model')}
        counts = {'stations':len(stations),'lines':len(lines),'exportable_lines':len(export_lines),'nodes':len(buses),
                  'source_nodes':len(nodes),'terminals':len(ends),'boundary_lines':len(boundary) if boundary_policy!='internal_only' else 0,
                  'excluded_boundary_lines':len(boundary) if boundary_policy=='internal_only' else 0,
                  **{k:len(v) for k,v in equipment.items()}}
        return {'scope':definition,'scope_ref':page['scope_ref'],'source_snapshot':self.backend.provenance(),
                'source_identity':identity,'adapter_version':VERSION,
                'capture':{'read_started_at':read_started_at,'read_completed_at':time.time(),
                           'source_transaction_consistency_verified':False,
                           'change_detection':'file_identity_before_after' if self.backend.driver.name=='sqlite' else 'connection_identity_only'},
                'selection':{'profile':profile,'min_ac_kv':threshold,'rule_version':self.rules['version'],
                             'rule_sha256':hashlib.sha256(json.dumps(self.rules,sort_keys=True).encode()).hexdigest(),
                             'boundary_policy':boundary_policy,'station_id':station_id,'model_time':'source_snapshot'},
                'counts':counts,'quality':quality,'buses':buses,'lines':export_lines,
                'source_records':{'grids':[{'ID':m['object_ref']['object_id'],'NAME':m['name'],'PARENT_ID':m['source_parent_id']} for m in grid_members], 'stations':stations,'lines':lines,'terminals':ends,'equipment':equipment,
                                  'topology':topology,'nodes':nodes,'parameters':parameters},'excluded':excluded}
