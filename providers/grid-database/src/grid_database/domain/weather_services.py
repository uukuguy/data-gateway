"""Declared weather/station relationships and explicit, non-imputed time alignment."""
from collections import defaultdict
from datetime import datetime, timedelta
import hashlib
import json
from grid_database.domain.business import BusinessObjects
from data_gateway.contracts import validate_window
from data_gateway.source_errors import SourceError
from grid_database.domain.observations import Observations, ZONE
from grid_database.domain.region_members import RegionMembers


def instant(value):
    parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    return parsed.replace(tzinfo=ZONE) if parsed.tzinfo is None else parsed.astimezone(ZONE)


def align_observations(weather, points):
    by_weather,by_metric=defaultdict(list),defaultdict(list)
    for row in weather:by_weather[instant(row['time'])].append(row)
    for point in points:by_metric[instant(point['time'])].append(point)
    rows=[]
    for stamp, records in sorted(by_weather.items()):
        matches=by_metric.get(stamp,[])
        status=('ambiguous' if len(records)>1 or len(matches)>1 else 'measurement_missing' if not matches else
                'measurement_invalid' if not matches[0]['valid'] else 'matched')
        rows.append({'time':stamp.isoformat(),'weather_records':records,
                     'measurement':matches[0] if len(matches)==1 else None,'status':status})
    return {'rows':rows,'alignment_axis':'weather_observation_instants','matching_rule':'exact_timestamp',
        'interpolation_performed':False,'weather_records_read':len(weather),'measurement_points_read':len(points),
        'unmatched_weather_instants':sum(r['status']!='matched' for r in rows),
        'measurement_points_not_on_weather_axis':sum(len(v) for k,v in by_metric.items() if k not in by_weather)}


class WeatherServices:
    def __init__(self,backend,schema='SG_DATACENTER'):
        self.backend,self.schema=backend,schema
        self.objects=BusinessObjects(backend,schema)

    def find(self,scope=None,name=None,station_ref=None,limit=20,offset=0,expected_query_ref=None):
        self.backend._page_limits(limit,offset)
        if limit>100:raise ValueError('Weather station page limit must be 1..100')
        identity=self.backend.driver.cache_identity()
        tables={}
        for kind,required in [('weather_station',{'ID','NAME','NEAR_STATION','LATITUDE','LONGITUDE'}),
                              ('common_station',{'ID','NAME','CONNECTIVE_PG_ID'}),('grid',{'ID','NAME'})]:
            try:table=self.backend._table(self.objects._table(kind))
            except ValueError as exc:raise SourceError('source_not_connected','Weather relationship source is absent') from exc
            definition=self.backend.describe_table(table.key)
            if not table.available:raise SourceError('source_not_connected','Weather relationship records are not connected')
            if definition['primary_key']!=['ID'] or not required.issubset(c['name'] for c in definition['columns']):
                raise SourceError('weather_schema_unsupported','Weather relationships require unique identities and explicit fields')
            tables[kind]=table
        conditions,params,scope_ref=[],[],None
        if name is not None:
            if not isinstance(name,str) or not name or len(name)>256:raise ValueError('name must be an exact source name up to 256 characters')
            conditions.append('w."NAME"=?');params.append(name)
        if station_ref is not None:
            detail=self.objects.get(station_ref)
            if station_ref['object_type']!='common_station' or detail['object'] is None:
                raise ValueError('station_ref must resolve to one common_station from this source')
            conditions.append('w."NEAR_STATION"=?');params.append(station_ref['object_id'])
        if scope is not None:
            service=RegionMembers(self.backend,self.schema);page=service.query(scope,limit=500)
            scope_ref=page['scope_ref'];ids=[m['object_ref']['object_id'] for m in page['members']]
            while page['next_offset'] is not None:
                page=service.query(scope,limit=500,offset=page['next_offset'],expected_scope_ref=scope_ref)
                ids.extend(m['object_ref']['object_id'] for m in page['members'])
            conditions.append('('+' OR '.join('s."CONNECTIVE_PG_ID" IN ('+','.join('?' for _ in ids[i:i+500])+')' for i in range(0,len(ids),500))+')' if ids else '1=0')
            params.extend(ids)
        revision='weather-query:'+hashlib.sha256(json.dumps([identity,scope_ref,name,station_ref],sort_keys=True).encode()).hexdigest()
        if expected_query_ref is not None and revision!=expected_query_ref:
            raise ValueError('Weather source or query changed; restart paging')
        sql='SELECT w."ID",w."NAME",w."NEAR_STATION",w."LATITUDE",w."LONGITUDE",s."ID" AS STATION_ID,s."NAME" AS STATION_NAME,s."CONNECTIVE_PG_ID" AS DECLARED_GRID_ID,g."ID" AS GRID_ID,g."NAME" AS GRID_NAME FROM '+tables['weather_station'].physical+' w LEFT JOIN '+tables['common_station'].physical+' s ON w."NEAR_STATION"=s."ID" LEFT JOIN '+tables['grid'].physical+' g ON s."CONNECTIVE_PG_ID"=g."ID"'
        if conditions:sql+=' WHERE '+' AND '.join(conditions)
        sql+=' ORDER BY w."ID"'
        sql,bound=self.backend.driver.page(sql,params,limit+1,offset)
        with self.backend.driver.session() as session:rows=session.read(sql,bound,limit+1)
        if identity!=self.backend.driver.cache_identity():raise SourceError('source_changed','Weather source changed during discovery')
        stations=[]
        for row in rows[:limit]:
            stations.append({'object':self.objects._object('weather_station',row),
                'station':self.objects._object('common_station',{'ID':row['STATION_ID'],'NAME':row['STATION_NAME']}) if row['STATION_ID'] is not None else None,
                'grid':self.objects._object('grid',{'ID':row['GRID_ID'],'NAME':row['GRID_NAME']}) if row['GRID_ID'] is not None else None,
                'declared_station_id':row['NEAR_STATION'],'declared_grid_id':row['DECLARED_GRID_ID'],
                'coordinates':{'latitude_source_value':row['LATITUDE'],'longitude_source_value':row['LONGITUDE'],'reference_system_verified':False},
                'association_status':'resolved' if row['STATION_ID'] is not None and row['GRID_ID'] is not None else 'missing_or_unresolved'})
        return {'stations':stations,'next_offset':offset+limit if len(rows)>limit else None,'query_ref':revision,
            'association_method':'source_NEAR_STATION_to_common_station_to_grid','station_observations_verified':False,
            'gaps':[{'reason':'weather_station_link_missing','message':'Some returned stations lack a resolved source station/grid relationship'}] if any(r['association_status']!='resolved' for r in stations) else [],
            'limitations':['Region filtering uses only declared station links; unlinked stations cannot be assigned a region',
                           'No geographic nearest-neighbor matching or coordinate conversion',
                           'Grid weather is not a weather-station time series; existing station history lacks required observation fields']}

    def align(self,gateway,metric_ref,start_time,end_time,measurement_source_id,weather_source_id):
        from grid_database.domain.object_metrics import ObjectMetrics
        start,end=validate_window(start_time,end_time)
        if end-start>timedelta(days=1):raise ValueError('Alignment window must not exceed 24 hours')
        if not isinstance(metric_ref,dict) or not isinstance(metric_ref.get('object_ref'),dict) or metric_ref['object_ref'].get('object_type')!='grid':
            raise ValueError('Alignment requires a discovered grid metric_ref')
        if any(not isinstance(s,str) or not s or len(s)>256 for s in [measurement_source_id,weather_source_id]):
            raise ValueError('Choose explicit nonempty measurement and weather source IDs')
        measurement=ObjectMetrics(gateway).query(metric_ref,start_time,end_time,source_id=measurement_source_id)
        if measurement['status'] not in {'ok','partial'} or not isinstance(measurement.get('data'),dict):
            raise SourceError('measurement_unavailable','Measurement query failed; inspect query_object_series first')
        weather=Observations(self.backend,self.schema).weather(metric_ref['object_ref'],start_time,end_time,source_id=weather_source_id,max_records=1000)
        data=align_observations(weather['observations'],measurement['data']['points'])
        gaps=list(weather['gaps'])+list(measurement.get('gaps',[]))
        if data['unmatched_weather_instants']:gaps.append({'reason':'alignment_incomplete','message':'Some weather instants have missing, invalid or ambiguous measurement records'})
        return {**data,'object_ref':metric_ref['object_ref'],'metric_ref':metric_ref,
            'measurement_source_id':measurement_source_id,'weather_source_id':weather_source_id,
            'measurement_provenance':measurement.get('provenance'),'gaps':gaps,
            'limitations':['Exact matching on weather observation instants only; other measurement timestamps are counted, not interpolated or returned',
                          'Data preparation only: no causal attribution, spatial interpolation or regional aggregation',
                          'Source units and null values are retained']}
