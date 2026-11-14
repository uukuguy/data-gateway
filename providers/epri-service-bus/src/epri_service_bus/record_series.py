"""Explicit, bounded conversion of saved bus records; no source requests."""
from copy import deepcopy
from datetime import datetime, timedelta
import math
from zoneinfo import ZoneInfo
from pydantic import Field
from typing import Literal, Annotated
from data_gateway.contracts import StrictModel, parse_time


class RecordSeriesMapping(StrictModel):
    source: str = Field(min_length=1)
    object_field: str = Field(min_length=1)
    metric_field: str = Field(min_length=1)
    data_source_field: str = Field(min_length=1)
    time_field: str = Field(min_length=1)
    value_fields: dict[str, Annotated[int, Field(strict=True, ge=0)]] = Field(min_length=1, max_length=60)
    timezone: str
    object_ids: list[str] = Field(min_length=1, max_length=5000)
    metric_id: str = Field(min_length=1)
    data_source_id: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    unit_basis: Literal['source_definition', 'engineering_inference', 'operator_configuration']
    unit_evidence: str = Field(min_length=1, max_length=4000)
    mapping_evidence: str = Field(min_length=1, max_length=4000)
    step_seconds: int = Field(strict=True, ge=1)
    start_time: str
    end_time: str


def convert(service, refs, mapping):
    spec=RecordSeriesMapping.model_validate(mapping)
    if not 1 <= len(refs) <= 128 or len(set(refs)) != len(refs):
        raise ValueError('1..128 distinct saved record references required')
    zone=ZoneInfo(spec.timezone);start=parse_time(spec.start_time);end=parse_time(spec.end_time)
    if not start < end or (end-start).total_seconds()%spec.step_seconds:
        raise ValueError('Bounded step-aligned window required')
    expected=int((end-start).total_seconds()/spec.step_seconds)*len(spec.object_ids)
    if expected>50000:raise ValueError('Grid budget exceeds 50000; convert disjoint windows then use checkpoint tasks')
    offsets=list(spec.value_fields.values())
    if len(set(offsets))!=len(offsets) or any(type(v) is not int or v<0 or v%spec.step_seconds for v in offsets):
        raise ValueError('Distinct nonnegative step-aligned slot offsets required')
    if any(not value.strip() for value in (spec.unit,spec.unit_evidence,spec.mapping_evidence)):
        raise ValueError('Explicit unit and mapping evidence required')
    source=service.models._source(spec.source)
    if source['origin']!='production':raise ValueError('Production-origin record source required; no test fallback')
    fp=service.models.fingerprint(spec.source);rows=[];seen=set();groups={};gaps=[];expanded_rows=0
    objects=set(spec.object_ids)
    if len(objects)!=len(spec.object_ids):raise ValueError('Distinct object identities required')
    for ref in refs:
        data=service.store.get(ref,'records')['data'];meta=data['metadata']
        if meta.get('model_source_id')!=spec.source or meta.get('model_source_fingerprint')!=fp:
            raise ValueError('Record source identity changed or mismatched')
        if meta.get('execution_location')!='source':
            raise ValueError('Only original source record pages can be converted; derived records require a separate semantics contract')
        groups.setdefault(meta.get('query_ref'),[]).append(meta)
        gaps.extend(deepcopy(meta.get('gaps',[])))
        expanded_rows+=len(data['rows'])*len(offsets)
        if expanded_rows>50000:raise ValueError('Conversion row budget exceeded')
        for record in data['rows']:
            oid=record.get(spec.object_field)
            if oid not in objects or record.get(spec.metric_field)!=spec.metric_id or record.get(spec.data_source_field)!=spec.data_source_id:
                raise ValueError('Record object, metric or data-source identity mismatch')
            value=record.get(spec.time_field)
            if not isinstance(value,str):raise ValueError('Explicit source timestamp string required')
            base=datetime.fromisoformat(value.replace('Z','+00:00'))
            if base.tzinfo is None:base=base.replace(tzinfo=zone)
            for field,offset in spec.value_fields.items():
                if field not in record:raise ValueError('Mapped value field missing')
                at=base+timedelta(seconds=offset)
                if not start<=at<end:continue
                if (at-start).total_seconds()%spec.step_seconds:raise ValueError('Off-grid record timestamp')
                key=(oid,at.timestamp())
                if key in seen:raise ValueError('Duplicate sample; select disjoint record pages')
                seen.add(key);value=record[field]
                try:value=float(value) if isinstance(value,str) and value.strip() else value
                except ValueError:value=None
                valid=type(value) in (int,float) and math.isfinite(value)
                rows.append({'object_id':oid,'time':at.isoformat(),'value':value if valid else None,'valid':valid})
    for query,pages in groups.items():
        ordered=sorted(pages,key=lambda m:m.get('page_index',0))
        size=ordered[0].get('page_size');count=ordered[0].get('source_reported_count')
        complete=(query is not None and type(size) is int and size>0 and type(count) is int and count>=0
                  and len(ordered)==max(1,math.ceil(count/size))
                  and [m.get('page_index') for m in ordered]==list(range(1,len(ordered)+1))
                  and all(m.get('page_size')==size and m.get('source_reported_count')==count and not m.get('truncated') for m in ordered)
                  and ordered[-1].get('next_page') is None and ordered[-1].get('complete') is True)
        if not complete:gaps.append({'reason':'record_query_coverage_incomplete','query_ref':query})
    valid_count=sum(row['valid'] for row in rows)
    if len(rows)<expected:gaps.append({'reason':'missing_samples','expected':expected,'observed':len(rows)})
    if valid_count<len(rows):gaps.append({'reason':'invalid_samples','count':len(rows)-valid_count})
    meta={'source_fingerprint':fp,'model_source_fingerprint':fp,'model_source_id':spec.source,
          'source_environment':'production','origin':source['origin'],'data_environment':source.get('data_environment','unknown'),
          'measurement_id':spec.metric_id,'source_id':spec.data_source_id,'data_type':'explicit_record_series',
          'unit':spec.unit,'unit_basis':spec.unit_basis,'unit_evidence':spec.unit_evidence,
          'mapping_evidence':spec.mapping_evidence,'record_mapping':spec.model_dump(mode='json'),
          'step_seconds':spec.step_seconds,'series_kind':'series','requested_objects':sorted(objects),
          'start_time':start.isoformat(),'end_time':end.isoformat(),'complete':not gaps,'gaps':gaps,
          'expected_samples':expected,'valid_samples':valid_count,'input_record_refs':refs,
          'source_accessed':False,'snapshot_consistency':'saved separate source requests; no transaction snapshot guarantee'}
    result=service._saved('dataset',{'rows':sorted(rows,key=lambda r:(r['object_id'],r['time'])),'metadata':meta},refs)
    result['data'].update(dataset_ref=result['data']['result_ref'],source_accessed=False)
    return result
