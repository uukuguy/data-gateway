"""Advisory source-page costing; never rewrite an in-flight business query."""
import math
import re
from .record_execution import QueryPlanError


def validate_time_filters(filters, definitions):
    types={row['PROPERTY_NAME_ENG']:str(row.get('DATA_TYPE') or '').upper() for row in definitions}
    for condition in filters:
        typ=types.get(condition['field'],'')
        if typ not in {'T','D','DATE','TIMESTAMP','DATETIME'}:
            continue
        values=condition['value'] if condition['op']=='in' else [condition['value']]
        if any(isinstance(v,(int,float,bool)) or (isinstance(v,str) and re.fullmatch(r'[+-]?\d+(?:\.\d+)?',v)) for v in values):
            raise QueryPlanError('source_time_requires_date_literal',field=condition['field'],source_type=typ,
                                 expected='source-supported date/time literal; measurement RPC milliseconds are not SQL timestamp literals')


def page_profile(plan,reported_count,payload_bytes,row_count):
    average=payload_bytes/max(1,row_count)
    recommended=min(200,max(1,int(1_048_576/max(1,average*4))))
    estimate=max(1,(reported_count+plan['page_size']-1)//plan['page_size'])
    planned=min(estimate,plan['max_source_calls'])
    blocked=planned>100 and recommended>=plan['page_size']*4
    return {'basis':'first observed page; byte estimate is conservative, not a source guarantee',
            'observed_mean_record_bytes':round(average,1),'estimated_full_source_calls':estimate,
            'recommended_page_size':recommended,'estimated_calls_at_recommended':max(1,(reported_count+recommended-1)//recommended),
            'requires_replan':blocked}


def replan_required(plan,state):
    return state in {'queued','running','paused'} and bool(plan.get('paging_profile',{}).get('requires_replan'))


def cost_gaps(plan,state):
    return [{'reason':'inefficient_source_paging','message':'首批源结果显示小页后台全扫调用成本过高；已暂停并保留结果。按原字段/条件新建适当源页计划，展示行数使用read_national_result.limit。'}] if replan_required(plan,state) else []
