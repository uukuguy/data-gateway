"""Source metadata and explicit-key measurement access, independent of business views."""
import hashlib
import json

from .contracts import Dataset, result, gap, validate_window
from .measurement import SourceError
from .source_metadata import CSVMetadataProvider, select_table, filter_rows

# Protocol routes declared by supplied service docs; these are not business mappings.
ROUTES = {'sg_con_pwrgrid_b': 'PwrgridConMeasure', 'sg_con_hvdcsys_b': 'HvdcsysConMeasure',
          'sg_con_section_b': 'SectionConMeasure'}


class MeasurementAccess:
    """Observe only this request's adapter calls; do not probe or retry the provider."""
    def __init__(self, measurement):
        self.measurement = measurement
        self.attempted = self.succeeded = self.failed = 0

    def query_series(self, *args, **kwargs):
        self.attempted += 1
        try:
            points = self.measurement.query_series(*args, **kwargs)
        except Exception:
            self.failed += 1
            raise
        self.succeeded += 1
        return points

    def provenance(self):
        return {'source_request_attempted': bool(self.attempted),
                'source_access': {'status': 'failed' if self.failed else 'succeeded' if self.succeeded else 'not_attempted',
                                  'attempted_requests': self.attempted, 'successful_requests': self.succeeded,
                                  'failed_requests': self.failed, 'scope': 'this_request_only'}}


class SourceAccess:
    def __init__(self, config, root, provider=None):
        self.config = config
        self.provider = provider or (CSVMetadataProvider(config,root) if config else None)

    def snapshot(self, refresh=False):
        if self.provider is None:
            raise SourceError('metadata_not_connected','Source metadata is not configured')
        return self.provider.snapshot(refresh)

    def provenance(self, snapshot):
        return {'metadata_origin':snapshot.origin, 'metadata_snapshot':snapshot.version,
                'measurement_availability_verified':False}

    def tables(self, refresh=False):
        try:
            s=self.snapshot(refresh)
        except SourceError as e:
            return result('unavailable',gaps=[gap(e.reason,str(e))])
        tables=[]
        for table in s.tables.values():
            item={k:v for k,v in table.items() if k!='rows'}
            item['source_query_method']=ROUTES.get(table['table'].lower())
            item['source_query_methods']=[item['source_query_method'],'GenericConMeasure'] if item['source_query_method'] else []
            item['source_data_types']=[0,1,2,9,10,11] if item['source_query_method'] else []
            item['metadata_only']=True
            tables.append(item)
        return result('ok',{'tables':tables},provenance=self.provenance(s))

    def query(self, table, query='', filters=None, limit=20, offset=0):
        if type(limit) is not int or type(offset) is not int or not 1<=limit<=100 or offset<0:
            raise ValueError('limit must be 1..100 and offset must be nonnegative')
        try:
            s=self.snapshot()
        except SourceError as e:
            return result('unavailable',gaps=[gap(e.reason,str(e))])
        source=select_table(s,table);rows=filter_rows(source,query,filters)
        return result('ok',{'table':table,'columns':source['columns'],'primary_key':source['primary_key'],'lookup_key_fields':source['lookup_key_fields'],
                           'rows':rows[offset:offset+limit],'total':len(rows),
                           'next_offset':offset+limit if offset+limit<len(rows) else None},
                      provenance={**self.provenance(s),'source_table':table,'source_revision':source.get('revision') or source.get('sha256')},
                      calculation={'operation':'source_metadata_query','measurement_availability_verified':False})

    def series(self, gateway, table, object_id, measurement_obj_id, measurement_id, start_time, end_time,
               source_id=None, interval_minutes=1, step_minutes=15, data_type=0,
               statistics=None, resolution='period', threshold=None, cache_mode='use', source_method=None):
        start,end=validate_window(start_time,end_time)
        try:
            s=self.snapshot()
        except SourceError as e:
            return result('unavailable',gaps=[gap(e.reason,str(e))],provenance={'source_request_attempted':False})
        source=select_table(s,table)
        declared=ROUTES.get(table.lower())
        method=source_method or ('GenericConMeasure' if data_type in {10,11} else declared)
        if not declared or method not in {declared,'GenericConMeasure'}:
            return result('unavailable',gaps=[gap('method_not_supported','No source query route configured for this table')],provenance={'source_request_attempted':False})
        objects=filter_rows(source,filters={'ID':object_id})
        measurement_table=next((t for t in s.tables.values() if t['table'].casefold()=='sg_sys_meas_b'),None)
        measures=filter_rows(measurement_table,filters={'OBJ_ID':measurement_obj_id,'MEAS_ID':measurement_id}) if measurement_table else []
        if len(objects)!=1 or len(measures)!=1:
            return result('unavailable',gaps=[gap('metadata_key_not_found','Exact object and measurement source keys are required')],
                          provenance={**self.provenance(s),'source_request_attempted':False})
        obj,meas=objects[0],measures[0]
        identity=json.dumps([table,object_id,measurement_obj_id,measurement_id,source_id,interval_minutes,step_minutes,data_type,method,s.version],ensure_ascii=False)
        dataset=Dataset(id='source.'+hashlib.sha256(identity.encode()).hexdigest()[:24],backend='measurement',
            object_name=obj.get('NAME') or object_id,indicator=meas.get('NAME_CHN') or measurement_id,
            definition=meas.get('DESCR') or '',unit=None,semantics_confirmed=False,
            object_id=object_id,measurement_id=measurement_id,source_id=source_id,method=method,
            interval_minutes=interval_minutes,step_minutes=step_minutes,data_type=data_type,
            metadata_source=f'{table}:ID={object_id}; SG_SYS_MEAS_B:OBJ_ID={measurement_obj_id},MEAS_ID={measurement_id}; snapshot={s.version}')
        # Isolate the explicit request; do not mutate the shared configured catalog.
        from .catalog import Catalog
        from .service import Gateway
        settings=gateway.catalog.settings.model_copy(update={'datasets':[dataset],
            'limits':gateway.limits if statistics is not None else gateway.limits.model_copy(update={'cache_path':None})})
        access = MeasurementAccess(gateway.measurement)
        temporary=Gateway(Catalog(settings,gateway.catalog.root),measurement=access)
        if statistics is None:
            response=temporary.get_operation_series(dataset.id,start.isoformat(),end.isoformat())
        else:
            response=temporary.get_operation_statistics([{'data_ref':dataset.id,'start_time':start.isoformat(),'end_time':end.isoformat(),
                'statistics':statistics,'resolution':resolution,'threshold':threshold}],cache_mode=cache_mode)
        response['provenance'].update(self.provenance(s))
        response['provenance'].update(source_table=table,
            source_metadata={'object':obj,'measurement':meas}, source_query_method=method)
        actual = response['data'][0]['result'] if statistics is not None and response.get('data') else response
        for target in (response, actual):
            target['provenance'].update(access.provenance())
            target['provenance'].update(source_table=table, object_name=dataset.object_name,
                indicator=dataset.indicator, unit=dataset.unit, data_ref=dataset.id,
                source_id=source_id, source_query_method=method,
                start_time=start.isoformat(), end_time=end.isoformat())
        response['provenance']['served_from_cache'] = bool(actual.get('provenance', {}).get('served_from_cache'))
        if statistics is None:
            response['provenance']['served_from_cache'] = False
        for item in actual.get('gaps', []):
            if item['reason'] == 'metadata_unconfirmed':
                item.update(reason='source_unit_not_provided',message='Source metadata does not provide a unit; values and source labels are returned without business reinterpretation')
        actual['provenance']['metadata_record_keys_verified'] = True
        actual['provenance']['business_classification_applied'] = False
        response['provenance']['measurement_availability_verified'] = bool((actual.get('calculation') or {}).get('valid_points') and not actual.get('provenance',{}).get('served_from_cache'))
        response['provenance']['verification_scope'] = 'requested_source_keys_and_window_only'
        if statistics is not None and response.get('data'):
            for item in response['data']:
                item['result']['provenance']['source_metadata']={'object':obj,'measurement':meas}
                item['result']['provenance']['metadata_snapshot']=s.version
        return response
