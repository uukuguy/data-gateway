"""Union of observed closed outage intervals, never a complete outage-history claim."""
from collections import defaultdict
from datetime import timedelta
from data_gateway.contracts import validate_window
from grid_database.domain.observations import Observations
from grid_database.domain.weather_services import instant


def summarize_outages(events,start_time,end_time):
    start,end=validate_window(start_time,end_time)
    if end-start>timedelta(days=31):raise ValueError('Outage summaries must not exceed 31 days')
    grouped=defaultdict(list);unattributed=0
    for event in events:
        if not event.get('source_id') or not event.get('device_id'):
            unattributed+=1;continue
        grouped[(event['source_id'],event['device_id'])].append(event)
    results=[]
    for (source,device),records in sorted(grouped.items()):
        versions=defaultdict(set)
        for r in records:
            if r.get('source_event_id'):
                try:
                    signature=(instant(r['occurred_at']),instant(r['ended_at']) if r['ended_at'] is not None else None)
                except (ValueError,TypeError):
                    signature=('invalid',str(r['occurred_at']),str(r['ended_at']))
                versions[str(r['source_event_id'])].add(signature)
        conflicts={key for key,values in versions.items() if len(values)>1}
        intervals=[];unknown=invalid=conflicted=0
        for r in records:
            if str(r.get('source_event_id')) in conflicts:
                conflicted+=1;continue
            try:
                left=instant(r['occurred_at'])
                if r['ended_at'] is None:
                    unknown+=1;continue
                right=instant(r['ended_at'])
                if right<=left:raise ValueError('nonpositive interval')
            except (ValueError,TypeError):
                invalid+=1;continue
            left=max(left,start);right=min(right,end)
            if right>left:intervals.append((left,right))
        merged=[]
        for left,right in sorted(set(intervals)):
            if merged and left<=merged[-1][1]:merged[-1]=(merged[-1][0],max(right,merged[-1][1]))
            else:merged.append((left,right))
        results.append({'source_id':source,'device_id':device,
            'feeder_ids':sorted({r['feeder_id'] for r in records if r.get('feeder_id')}),
            'source_records':len(records),'unknown_end_records':unknown,'invalid_interval_records':invalid,
            'conflicting_event_ids':sorted(conflicts),'conflicting_records_excluded':conflicted,
            'repeated_closed_intervals':len(intervals)-len(set(intervals)),
            'observed_closed_union_seconds':sum((right-left).total_seconds() for left,right in merged),
            'intervals':[{'start_time':left.isoformat(),'end_time':right.isoformat()} for left,right in merged]})
    return {'groups':results,'unattributed_records':unattributed,'actual_total_outage_verified':False,
            'sources_merged':False,'latest_version_selected':False,
            'gaps':[{'reason':'observed_outages_only','message':'Only unambiguous closed imported records are counted; missing history, unknown ends and conflicting versions are not filled'}],
            'limitations':['Seconds represent the clipped union per device and source, not system outage duration or reliability indices',
                          'No event ordering or present-state reconstruction; unknown ends do not imply ongoing outage']}


class OutageSummary:
    def __init__(self,backend,schema='SG_DATACENTER'):
        self.observations=Observations(backend,schema)

    def query(self,start_time,end_time,device_id=None,feeder_id=None,source_id=None,max_records=500):
        evidence=self.observations.events('transformer_outage',start_time,end_time,device_id,feeder_id,source_id,max_records,time_selection='overlap')
        summary=summarize_outages(evidence['events'],start_time,end_time)
        summary['gaps']+=evidence['gaps']
        summary['missing_tables']=evidence['missing_tables']
        summary['source_event_records']=len(evidence['events'])
        return summary
