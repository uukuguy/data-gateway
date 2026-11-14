"""Discover and call source-native read-only measurement queries, without CSV prerequisites."""
import json
import math
from datetime import timedelta
from typing import Literal

from pydantic import Field, StrictStr, field_validator

from data_gateway.contracts import StrictModel, gap, result, validate_window
from .measurement import METHODS, SourceError, parse_payload

PREFIX = 'dcloud.bigdata.measure.'
OBJECT_NAMES = {'Pwrgrid': '电网', 'Plant': '发电厂', 'Substation': '变电站', 'Section': '断面',
                'Hvdcsys': '直流输电系统', 'Converter': '换流器', 'Conversubstation': '换流站',
                'ConnectionLine': '联络线', 'Esunit': '储能单元', 'Generic': '通用对象', 'Industry': '行业负荷',
                'Generator': '发电机', 'Acline': '交流线路', 'Dcline': '直流线路', 'Busbar': '母线',
                'TransformerWind': '变压器绕组', 'Breaker': '断路器', 'Disconnect': '隔离开关',
                'GroundDis': '接地刀闸', 'ShuntReactor': '并联电抗器', 'ShuntCapacitor': '并联电容器',
                'SeriesCapacitor': '串联电容器', 'SeriesReactor': '串联电抗器', 'Svc': 'SVC', 'Svg': 'SVG',
                'SyncCondenser': '同步调相机'}


class MeasurementObject(StrictModel):
    sgDevId: StrictStr = Field(min_length=1, description='准确源对象编码；保留前导零。线路传线端/线段ID。')
    sgStId: StrictStr | None = Field(default=None, description='厂站编码；线路不传。')


class MeasurementRequest(StrictModel):
    ids: list[MeasurementObject] = Field(min_length=1, max_length=50)
    measType: StrictStr = Field(min_length=1, description='准确源量测/指标编码，不根据名称猜测。')
    startTime: str = Field(description='带时区ISO时间；查询[startTime,endTime)。')
    endTime: str = Field(description='带时区ISO时间；右端不包含，最长31天。')
    dataType: Literal[0, 1, 2, 9, 10, 11] = 0
    dataSourceId: StrictStr | None = Field(default=None, description='源机构ID；省略时由源解析，网关不声称知道实际选中机构。')
    interval: Literal[1, 5, 15, 60, 101] | None = Field(default=None, description='量测必填；分钟表周期，101为电网秒级。特征值不传。')
    timeSpace: int | None = Field(default=None, strict=True, ge=1, le=86400,
                                  description='量测必填：通常为分钟步长；秒级按源规则，特征值不传。')

    @field_validator('dataType', 'interval', mode='before')
    @classmethod
    def integer_modes(cls, value):
        if value is not None and type(value) is not int:
            raise ValueError('dataType and interval must be JSON integers')
        return value


def rules(service, method):
    feature = 'Calculate' in service
    seconds = method in {'PwrgridConMeasure', 'PwrgridFMeasure'}
    modes = [0, 1, 9] if feature else [0, 1, 9]
    if method == 'PwrgridConMeasure': modes.append(2)
    if method in {'GenericConMeasure', 'IndustryConMeasure'}: modes.extend([10, 11])
    if method == 'IndustryConMeasure': modes = [0, 10, 11]
    return {
        'data_types': sorted(modes),
        'intervals': [] if feature else ([1, 5, 15, 60, 101] if seconds else [1, 5, 15, 60]),
        'requires_interval_and_timeSpace': not feature,
        'source_required_for_raw_features': feature,
        'source_must_be_empty_for_clean_or_indicator_features': feature,
        'energy_timeSpace': [15, 60] if method in {'GenericConMeasure', 'IndustryConMeasure'} else [],
        'line_station_must_be_empty': method.startswith(('Acline', 'Dcline')),
        'feature_semantics': '源预计算特征字段，按源create_time/桶口径；不等于网关按请求窗口重算' if feature else None,
        'seconds_semantics': 'interval=101为秒级频率；不进入网关分钟重采样或统计缓存' if seconds else None,
        'industry_semantics': '源行业表为15分钟；文档对仅生数据与电量10/11有差异，电量模式按源实际响应核对，步长15/60' if method == 'IndustryConMeasure' else None,
        'deprecated': method == 'PwrgridMeasure',
    }


def live_methods(gateway, timeout=None):
    if gateway.catalog.settings.measurement.mode == 'disabled':
        raise SourceError('source_not_connected', 'Measurement provider is disabled')
    if gateway.catalog.settings.measurement.discovery_manifest:
        from .service_manifest import read_manifest
        return read_manifest(gateway.catalog.settings.measurement,gateway.catalog.root)
    return gateway.measurement.transport.discover() if timeout is None else gateway.measurement.transport.discover(timeout=timeout)


def discover(gateway):
    from data_gateway.tool_profiles import publication
    profile=publication(gateway)
    if not profile['service_bus']['enabled']:
        alternatives=[name for name in ['list_object_metrics','discover_metric_sources','query_object_series','query_database_series'] if name in profile['configured_tools']]
        return result('unavailable',{'backend':gateway.catalog.settings.data_backend,'alternative_tools':alternatives},
                      gaps=[gap('backend_not_applicable','当前后端未启用服务总线；请使用当前模式提供的指标发现与查询工具')])
    try:
        advertised = live_methods(gateway)
    except SourceError as error:
        return result('error', gaps=[gap(error.reason, str(error))],
                      provenance={'service_discovery': 'failed', 'measurement_availability_verified': False})
    services = []
    for service, methods in sorted(advertised.items()):
        entries = []
        for method, dto in sorted(methods.items()):
            supported = method in METHODS.get(service, set()) and dto == PREFIX+('CalMeasDataRequest' if 'Calculate' in service else 'MeasDataRequest')
            entries.append({'method': method, 'object_kind': next((name for prefix, name in OBJECT_NAMES.items() if method.startswith(prefix)), '未识别源对象类型'),
                            'request_class': dto, 'callable': supported,
                            'tool': 'query_measurement_history' if supported else None,
                            'parameters': {'schema_ref': '#/request_schema', 'required': ['ids', 'measType', 'startTime', 'endTime', 'dataType'] + ([] if 'Calculate' in service else ['interval', 'timeSpace'])},
                            'constraints': rules(service, method),
                            'live_data_verified': False,
                            'reason': None if supported else 'Source method or DTO requires adapter support'})
        services.append({'service': service, 'kind': 'source_features' if 'Calculate' in service else 'source_series',
                         'methods': entries})
    count = sum(len(s['methods']) for s in services)
    supported = sum(m['callable'] for s in services for m in s['methods'])
    return result('ok' if count and count == supported else 'partial' if count else 'unavailable',
                  {'source_environment': gateway.catalog.settings.measurement.source_environment, 'services': services, 'method_count': count, 'callable_method_count': supported,
                   'request_schema': MeasurementRequest.model_json_schema(),
                   'limits': {'max_objects': 50, 'max_window_days': 31,
                              'max_output_records': gateway.limits.max_output_points,
                              'max_scan_points': gateway.limits.max_scan_points},
                   'metadata_discovery': {'tools': [],
                       'scope': '对象、指标和机构编码来自另行授权的目录服务；已有准确编码即可调用。',
                       'source_id_catalog_available': False, 'unit_confirmation_required': True},
                   'workflow': ['发现服务与方法及其constraints', '从另行授权的目录服务取得准确对象、指标与来源编码',
                                '按明确源编码调用query_measurement_history', '核对source_access、记录与缺口后由应用组合分析'],
                   'not_exposed': ['process_request传输入口', '未在当前提供者登记的脱敏服务'],
                   'record_contract': {'series': 'time为源时间（可能epoch毫秒）；isNull=1有效、0缺测；保留value/problemType/collectTime，零值不是缺测',
                       'features': '保留average/max_value/max_value_time/min_value/min_value_time/integral_power/create_time；按源桶口径，不是按请求窗口重算'},
                   'source_format': 'objects[{object:{sgDevId,sgStId},records:[源记录]}]，不改写源值、质量字段或特征值',
                   'synchronization': {'mode': 'scanned_manifest' if gateway.catalog.settings.measurement.discovery_manifest else 'live_provider',
                       'scan_required': bool(gateway.catalog.settings.measurement.discovery_manifest) and not count,
                       'empty_registry_action': '运行配置驱动扫描同步服务目录；网关下次发现/调用自动读取，不需重启'},
                   'cache': '原生查询不缓存；当前调查工具通过数据集引用复用已获取结果'},
                  gaps=[] if count == supported and count else [gap('service_coverage_gap', 'See callable flags and deployed method count')],
                  provenance={'provider': {'host': gateway.catalog.settings.measurement.host,
                                          'port': gateway.catalog.settings.measurement.port,
                                          'group': gateway.catalog.settings.measurement.group},
                              'service_discovery': 'scanned_manifest' if gateway.catalog.settings.measurement.discovery_manifest else 'live_provider',
                              'measurement_availability_verified': False,
                              'transport': 'dubbo_diagnostic'})


def prepare(gateway, service, method, request, advertised):
    if service not in METHODS or method not in METHODS[service] or method not in advertised.get(service, {}):
        raise ValueError('Method must be an allowed query advertised by discover_measurement_services')
    dto = PREFIX+('CalMeasDataRequest' if 'Calculate' in service else 'MeasDataRequest')
    if advertised[service][method] != dto:
        raise ValueError('Provider request DTO does not match supported contract')
    req = MeasurementRequest.model_validate(request)
    start, end = validate_window(req.startTime, req.endTime)
    if end-start > timedelta(days=31): raise ValueError('Source-native window must not exceed 31 days')
    if any(not o.sgDevId.strip() for o in req.ids) or not req.measType.strip():
        raise ValueError('Source codes must not be blank')
    keys = [(o.sgDevId, o.sgStId or '') for o in req.ids]
    if len(keys) != len(set(keys)): raise ValueError('Duplicate source object keys')
    constraints = rules(service, method)
    if req.dataType not in constraints['data_types']: raise ValueError('dataType is not supported for this method')
    if constraints['line_station_must_be_empty'] and any(o.sgStId for o in req.ids):
        raise ValueError('Line queries use segment/end ID without station')
    if 'Calculate' in service:
        if req.interval is not None or req.timeSpace is not None: raise ValueError('Source features do not take interval/timeSpace')
        if (req.dataType == 0 and not req.dataSourceId) or (req.dataType != 0 and req.dataSourceId):
            raise ValueError('Raw features require dataSourceId; clean/indicator features require it empty')
    else:
        if req.interval not in constraints['intervals'] or req.timeSpace is None:
            raise ValueError('Measurement requires supported interval and timeSpace')
        if req.interval != 101 and (req.timeSpace < req.interval or req.timeSpace % req.interval):
            raise ValueError('timeSpace must be >= interval and a multiple of it')
        if method == 'PwrgridFMeasure' and req.interval != 101: raise ValueError('PwrgridFMeasure requires explicit interval=101')
        if method == 'IndustryConMeasure' and req.dataType == 0 and req.interval != 15:
            raise ValueError('Industry raw measurements require interval=15')
        if req.dataType in {10, 11} and req.timeSpace not in {15, 60}:
            raise ValueError('Energy query requires timeSpace 15 or 60')
        # Conservative scan estimate includes underlying minute input for source energy aggregation.
        seconds = 1 if req.interval == 101 else (60 if req.dataType in {10, 11} else req.interval*60)
        if math.ceil((end-start).total_seconds()/seconds)*len(req.ids) > gateway.limits.max_scan_points:
            raise ValueError('Source-native scan estimate exceeds max_scan_points; split the window')
    payload = req.model_dump(exclude_none=True)
    payload.update({'class': dto, 'startTime': int(start.timestamp()*1000), 'endTime': int(end.timestamp()*1000)-1})
    return req, payload


def query(gateway, service, method, request, *, advertised=None, timeout=None, output_limit=None):
    provenance = {'service': service, 'method': method, 'origin': 'source', 'source_environment': gateway.catalog.settings.measurement.source_environment, 'served_from_cache': False,
                  'metadata_validation': 'explicit_caller_keys_not_business_confirmed', 'unit': None,
                  'source_access': {'status': 'not_attempted', 'attempted_requests': 0,
                                    'successful_requests': 0, 'failed_requests': 0, 'scope': 'this_request_only'}}
    attempted = False
    try:
        advertised = live_methods(gateway) if advertised is None else advertised
        req, payload = prepare(gateway, service, method, request, advertised)
        attempted = True
        raw = gateway.measurement.transport.invoke(service, method, payload, timeout=gateway.limits.max_query_seconds if timeout is None else timeout)
        try:
            mapping = parse_payload(raw)
        except ValueError as error:
            raise SourceError('source_protocol_error', 'Invalid source JSON number or encoding') from error
        provenance['source_access'].update(status='succeeded', attempted_requests=1, successful_requests=1)
        objects = [];seen = set();record_count = 0
        expected = {(o.sgDevId, o.sgStId or '') for o in req.ids}
        for key, records in mapping.items():
            obj = json.loads(key)
            identity = (obj.get('sgDevId'), obj.get('sgStId') or '')
            if 'sgStId' not in obj:
                candidates = [item for item in expected if item[0] == obj.get('sgDevId')]
                if len(candidates) != 1:
                    raise SourceError('source_protocol_error', 'Ambiguous source object without station')
                identity = candidates[0]
            if identity not in expected or identity in seen or not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
                raise SourceError('source_protocol_error', 'Unexpected source object or records')
            seen.add(identity);record_count += len(records)
            if record_count > (gateway.limits.max_output_points if output_limit is None else output_limit):
                raise SourceError('source_response_limit', 'Source records exceed output limit; split query')
            objects.append({'object': obj, 'records': records})
        # Preserve omitted requested objects explicitly; do not silently drop batch gaps.
        for o in req.ids:
            if (o.sgDevId, o.sgStId or '') not in seen: objects.append({'object': o.model_dump(exclude_none=True), 'records': []})
        empty = [o['object'] for o in objects if not o['records']]
        gaps = [gap('source_unit_not_provided', 'Units and business interpretation are not confirmed by this source-native interface')]
        if empty: gaps.insert(0, gap('no_records', 'Source returned no records for these requested objects', scope={'objects': empty}))
        if method == 'PwrgridMeasure': gaps.append(gap('deprecated_source_method', 'Prefer PwrgridConMeasure'))
        return result('partial' if record_count else 'unavailable', {'objects': objects, 'record_count': record_count},
                      gaps=gaps, provenance=provenance,
                      calculation={'operation': 'source_precomputed_features' if 'Calculate' in service else 'source_native_query',
                                   'location': 'source', 'interval': '[startTime,endTime)',
                                   'record_semantics': '源记录原字段；特征值按源桶口径，不代表窗口内重新计算'})
    except SourceError as error:
        provenance['source_access'].update(status='failed' if attempted else 'not_attempted',
            attempted_requests=int(attempted), successful_requests=0, failed_requests=int(attempted))
        return result('error', gaps=[gap(error.reason, str(error))], provenance=provenance)
    except (json.JSONDecodeError, TypeError, AttributeError) as error:
        provenance['source_access'].update(status='failed', attempted_requests=int(attempted), successful_requests=0, failed_requests=int(attempted))
        return result('error', gaps=[gap('source_protocol_error', str(error))], provenance=provenance)
