"""Source-evidenced transfer routes and plan variants, without invented forecasts."""
from datetime import date
from data_gateway.source_errors import SourceError
from grid_database.domain.source_semantics import SourceSemantics

ROUTES = {
    'corridor': ('SG_CON_CPSMCORRIDOR_B', 'CORRIDROR_ID', 'CORRIDROR_NAME', 'CORRIDOR'),
    'tie_line': ('SG_CON_CPSMTLINE_B', 'TLINE_ID', 'TLINE_NAME', 'TRANSTIELINE'),
}


class TransferPlans:
    def __init__(self, backend, schema='SG_DATACENTER'):
        self.backend, self.schema = backend, schema

    def _definition(self, route_type):
        if route_type not in ROUTES:
            raise ValueError('route_type must be corridor or tie_line')
        return ROUTES[route_type]

    def find(self, route_type, name=None, route_id=None, limit=20, offset=0):
        table, key, label, _ = self._definition(route_type)
        filters = {}
        for field, value in [(key, route_id), (label, name)]:
            if value is not None:
                if not isinstance(value, str) or not value or len(value) > 256:
                    raise ValueError('Route name and ID must be nonempty strings up to 256 characters')
                filters[field] = value
        page = self.backend.query_records(self.schema+'.'+table, filters=filters, limit=limit, offset=offset)
        return {'routes': [{'route_ref': {'source_instance': self.backend.source_id, 'route_type': route_type, 'route_id': r[key]},
            'name': r[label], 'name_quality': 'missing_or_placeholder' if r[label] is None or str(r[label]).strip().lower() in {'','null','none'} else 'provided', 'start_node_id': r.get('START_NODE_ID'), 'end_node_id': r.get('END_NODE_ID'),
            'source_evidence': {'table': self.schema+'.'+table, 'key': {key: r[key]}},
            'query_tool': 'query_transfer_plans'} for r in page['rows']],
            'next_offset': page['next_offset'], 'stable_ordering': page['stable_ordering'],
            'limitations': ['Market transfer route; not a verified electrical path or section membership']}

    def query(self, route_ref, trading_date, plan_type='day_ahead', source_id=None, data_type=None, case_id=None, max_records=20):
        if not isinstance(route_ref, dict) or set(route_ref) != {'source_instance', 'route_type', 'route_id'}:
            raise ValueError('Use the complete discovered route_ref')
        if route_ref['source_instance'] != self.backend.source_id:
            raise ValueError('Route belongs to another source instance')
        day = date.fromisoformat(trading_date)
        if day.isoformat() != trading_date:
            raise ValueError('trading_date must be YYYY-MM-DD')
        if plan_type not in {'day_ahead', 'intraday'}:
            raise ValueError('plan_type must be day_ahead or intraday')
        if type(max_records) is not int or not 1 <= max_records <= min(100, self.backend.max_rows):
            raise ValueError('max_records must be 1..100 within backend page limit')
        if case_id is not None and plan_type != 'intraday':
            raise ValueError('case_id only applies to intraday plans')
        definition, key, _, suffix = self._definition(route_ref['route_type'])
        routes = self.find(route_ref['route_type'], route_id=route_ref['route_id'], limit=2)['routes']
        if len(routes) != 1:
            raise SourceError('route_identity_unresolved', 'Route did not resolve to one source record')
        table = self.schema+'.'+definition[:-2]+'_F_'+suffix+('DAM' if plan_type == 'day_ahead' else 'IDM')+'_'+str(day.year)
        if not any(t.key.casefold() == table.casefold() for t in self.backend._catalog()):
            raise SourceError('plan_partition_not_available', 'No imported plan partition for this trading year and kind')
        filters = {key: route_ref['route_id'], 'PDATE': trading_date}
        for field, value in [('DATASOURCE_ID', source_id), ('DATA_TYPE', data_type), ('CASE_ID', case_id)]:
            if value is not None:
                filters[field] = value
        page = self.backend.query_records(table, filters=filters, limit=max_records)
        if page['next_offset'] is not None:
            raise SourceError('source_response_limit', 'Too many plan variants; select source, data_type or case_id')
        plans = []
        semantics = SourceSemantics(self.backend, self.schema)
        for row in page['rows']:
            object_code, object_name = ('0430','CPSMCORRIDOR') if route_ref['route_type']=='corridor' else ('0429','CPSMTLINE')
            metric = semantics.metric(object_code, object_name, row['DATA_TYPE'])
            direction = semantics.dictionary(table, 'TLINE_DIRECTION', row.get('TLINE_DIRECTION'))
            slots = [{'source_slot': f'V{minute//60:02d}{minute%60:02d}',
                      'source_value': row.get(f'V{minute//60:02d}{minute%60:02d}'),
                      'source_field_present': f'V{minute//60:02d}{minute%60:02d}' in row} for minute in range(15,1441,15)]
            plans.append({'trading_date': row['PDATE'], 'source_id': row['DATASOURCE_ID'],
                'data_type_code': row['DATA_TYPE'], 'case_id': row.get('CASE_ID'), 'updated_at': row.get('UPDATE_TIME'),
                'corridor_id': row.get('CORRIDROR_ID'), 'tie_line_id': row.get('TLINE_ID'),
                'direction_code': row.get('TLINE_DIRECTION'), 'direction': direction, 'slots': slots,
                'unit': metric['unit'], 'metric_definition': metric,
                'source_evidence': {'table': table}})
        return {'route': routes[0], 'plan_type': plan_type, 'plans': plans, 'selected_latest': False,
                'gaps': [{'reason': 'plan_value_semantics_unverified',
                    'message': 'Slot boundary convention and historical publication visibility remain unverified; per-plan units/directions resolved only with source evidence'}] +
                    ([] if plans else [{'reason': 'no_plan_records', 'message': 'No plan matched the selected trading date and variant'}]),
                'limitations': ['PDATE is trading date; UPDATE_TIME is update time, not verified issue time',
                    'All matching source/case/type variants are separate; no automatic latest selection',
                    'V0015..V2400 labels preserved; no conversion to interval start or forecast target timestamps',
                    'These are transfer plan records, not generic load or renewable generation forecasts']}

    def paths(self, route_ref, limit=10, offset=0, path_id=None):
        if not isinstance(route_ref, dict) or set(route_ref)!={'source_instance','route_type','route_id'}:
            raise ValueError('Use the complete discovered route_ref')
        if route_ref['source_instance']!=self.backend.source_id or route_ref['route_type']!='corridor':
            raise ValueError('Path membership requires a corridor from this source')
        if type(limit) is not int or not 1<=limit<=20:
            raise ValueError('Path page limit must be 1..20')
        routes = self.find('corridor',route_id=route_ref['route_id'],limit=2)['routes']
        if len(routes)!=1:
            raise SourceError('route_identity_unresolved','Corridor did not resolve uniquely')
        table = self.schema+'.SG_CON_CPSMPATH_B'
        filters = {'CORRIDROR_ID':route_ref['route_id']}
        if path_id is not None:
            if not isinstance(path_id,str) or not path_id or len(path_id)>256:
                raise ValueError('path_id must be a nonempty source identifier up to 256 characters')
            filters['PATH_ID'] = path_id
        page = self.backend.query_records(table,filters=filters,limit=limit,offset=offset)
        paths, gaps = [], []
        semantics = SourceSemantics(self.backend,self.schema)
        member_budget = 200
        for path in page['rows']:
            group = self.schema+'.SG_CON_CPSMPATH_B_GROUP'
            members = self.backend.query_records(group,filters={'PATH_ID':path['PATH_ID']},limit=min(member_budget,self.backend.max_rows))
            if members['next_offset'] is not None or len(members['rows'])>member_budget:
                raise SourceError('source_response_limit','Path membership exceeds budget; request fewer paths')
            member_budget -= len(members['rows'])
            if member_budget==0 and path is not page['rows'][-1]:
                raise SourceError('source_response_limit','Path membership exceeds budget; request fewer paths')
            resolved = []
            for member in members['rows']:
                matches = self.find('tie_line',route_id=member['TLINE_ID'],limit=2)['routes']
                direction = semantics.dictionary(group,'TLINE_DIRECTION',member.get('TLINE_DIRECTION'))
                state = 'resolved' if len(matches)==1 else 'unresolved_or_ambiguous'
                if matches and matches[0]['name_quality']=='missing_or_placeholder':
                    gaps.append({'reason':'path_member_name_missing','message':member['TLINE_ID']})
                if state!='resolved' or direction['status']!='resolved':
                    gaps.append({'reason':'path_member_unresolved','message':path['PATH_ID']+':'+member['TLINE_ID']})
                resolved.append({'tie_line':matches[0] if len(matches)==1 else None,
                    'tie_line_id':member['TLINE_ID'],'identity_status':state,
                    'sequence_source_value':member.get('TLINE_NO'),'direction':direction,
                    'source_evidence':{'table':group,'record':member}})
            if not resolved:
                gaps.append({'reason':'path_members_missing','message':path['PATH_ID']})
            paths.append({'path_id':path['PATH_ID'],'name':path.get('PATH_NAME'),
                'members':resolved,'source_evidence':{'table':table,'key':{'PATH_ID':path['PATH_ID']}}})
        return {'route':routes[0],'paths':paths,'next_offset':page['next_offset'],
            'stable_ordering':page['stable_ordering'],'gaps':gaps,'electrical_path_verified':False,
            'limitations':['Source market path membership; not validated electrical continuity or physical line membership',
                          'Alternative paths remain separate; sequence codes are preserved, not lexically inferred as traversal order']}
