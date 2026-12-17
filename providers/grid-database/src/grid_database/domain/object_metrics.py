"""Business object → source metric definition → explicit shared series adapter."""
import re
from grid_database.domain.business import BusinessObjects
from grid_database.domain.coverage_index import check_source_revision, source_revision
from data_gateway.source_errors import SourceError


def _code(value):
    if type(value) is int:
        return str(value)
    return value if isinstance(value, str) and value.strip() else None


def _verify_metrics(rows, filters):
    for row in rows:
        if not _code(row.get('MEAS_ID')) or not _code(row.get('OBJ_ID')):
            raise SourceError('metric_identity_invalid', 'Metric definition lacks a reusable identity')
        if any(_code(row.get(key)) != _code(value) for key, value in filters.items()):
            raise SourceError('metric_identity_mismatch', 'Database equality matched a different metric identity')


def _unit_table(backend, schema):
    key = (schema + '.SG_DIC_MEASTYPE').casefold()
    matches = [t for t in backend._catalog() if t.key.casefold() == key]
    if len(matches) != 1 or not matches[0].available:
        return None
    table = matches[0].key
    fields = {c['name'] for c in backend.describe_table(table)['columns']}
    return table if {'CODE', 'DIMENSION'} <= fields else None


class ObjectMetrics:
    def __init__(self, gateway, schema='SG_DATACENTER'):
        self.gateway, self.schema = gateway, schema
        self.metadata = gateway.metadata_database
        self.objects = BusinessObjects(self.metadata, schema) if self.metadata else None

    def _revision(self):
        return source_revision(self.gateway)

    def list(self, object_ref, limit=50, offset=0, measurement_id=None, query='', expected_definition_revision=None):
        if self.metadata is None:
            raise SourceError('metadata_not_connected', 'Business metric definitions are not configured')
        revision = self._revision()
        if expected_definition_revision is not None and expected_definition_revision != revision:
            raise SourceError('metric_revision_changed',
                              '指标版本已变更。丢弃之前的分页结果，保持对象和筛选条件，从首页重新发现指标。')
        detail = self.objects.get(object_ref)
        if detail['object'] is None:
            raise SourceError('object_not_found', 'Metric discovery requires one verified business object')
        table = self.objects._table(object_ref['object_type'])
        explicit_identities = {'storage_unit':('0160','ESUNIT'), 'line_end':('1210','ACLINEEND'),
                               'generator':('1101','GENERATOR')}
        if object_ref['object_type'] in explicit_identities:
            code, name = explicit_identities[object_ref['object_type']]
            definitions = self.metadata.query_records(self.schema+'.SG_META_OBJECT', filters={'CODE':code},limit=2)['rows']
            if len(definitions)!=1 or _code(definitions[0].get('CODE')) != code or definitions[0].get('NAME_ENG')!=name or definitions[0].get('EFFECT_FLAG')!='Y':
                raise SourceError('metric_object_binding_unverified','Source object type differs from the approved adapter')
            filters = {'OBJ_ID':code}
            # Generator table names are also present on grid definitions.
            if object_ref['object_type'] == 'generator':
                filters['TABLE_NAME_ENG'] = table.rsplit('.', 1)[-1]
        else:
            filters = {'TABLE_NAME_ENG': table.rsplit('.', 1)[-1]}
        if measurement_id is not None:
            filters['MEAS_ID'] = measurement_id
        metric_table = self.schema + '.SG_SYS_MEAS_B'
        fields = {c['name'] for c in self.metadata.describe_table(metric_table)['columns']}
        if not {'OBJ_ID', 'MEAS_ID', *filters} <= fields:
            raise SourceError('metric_schema_not_supported', 'Metric definition lacks required identity or binding columns')
        page = self.metadata.query_records(metric_table, filters=filters, query=query, limit=limit, offset=offset)
        _verify_metrics(page['rows'], filters)
        same_identity_domain = bool(self.gateway.database and self.gateway.database.source_id == self.metadata.source_id)
        metrics = []
        codes = list(dict.fromkeys(code for row in page['rows'] if (code := _code(row.get('MEAS_TYPE')))))
        unit_table = _unit_table(self.metadata, self.schema) if codes else None
        unit_cache = {}
        if unit_table:
            from grid_database.database.drivers import quote
            source_table = self.metadata.require_physical_table(unit_table)
            definition = self.metadata.describe_table(unit_table)
            columns = {col['name']: col['data_type'] for col in definition['columns']}
            # One bounded, parameterized read per chunk. A duplicate code is
            # ambiguous and therefore never produces an inferred unit.
            for start in range(0, len(codes), 40):
                chunk = codes[start:start + 40]
                predicate = ' OR '.join(self.metadata.driver.comparison(
                    quote('CODE'), '=', columns['CODE']) for _ in chunk)
                sql = ('SELECT ' + quote('CODE') + ', ' + quote('DIMENSION') +
                       ' FROM ' + source_table.physical + ' WHERE ' + predicate)
                try:
                    with self.metadata.driver.session() as session:
                        units = session.read(sql, tuple(chunk), max_rows=min(self.metadata.max_rows, len(chunk) * 2))
                except SourceError as exc:
                    if exc.reason != 'source_response_limit':
                        raise
                    # A non-unique source dictionary needs the existing
                    # bounded per-code lookup to classify ambiguity.
                    for code in chunk:
                        found = self.metadata.query_records(unit_table, filters={'CODE': code}, limit=2)['rows']
                        unit_cache[code] = (found[0].get('DIMENSION') if len(found) == 1
                                            and _code(found[0].get('CODE')) == code else None)
                    continue
                grouped = {code: [] for code in chunk}
                for unit in units:
                    grouped.get(_code(unit['CODE']), []).append(unit.get('DIMENSION'))
                unit_cache.update({code: values[0] if len(values) == 1 else None
                                   for code, values in grouped.items()})
        data_catalog = self.gateway.database._catalog() if same_identity_domain else ()
        partition_summary = {}
        for row in page['rows']:
            label = row.get('NAME_CHN') or row.get('DESCR')
            obsolete = any('作废' in str(row.get(k) or '') for k in ['NAME_CHN', 'DESCR'])
            unit = unit_cache.get(_code(row.get('MEAS_TYPE')))
            options = []
            if same_identity_domain and not obsolete:
                for mapping in self.gateway.catalog.settings.database_series:
                    if mapping.object_table and mapping.object_table.casefold() == table.casefold() and mapping.object_type == row['OBJ_ID']:
                        pattern = re.compile(re.escape(mapping.table_pattern).replace(r'\{year\}', r'(\d{4})'), re.IGNORECASE)
                        years = []
                        for source_table in data_catalog:
                            match = pattern.fullmatch(source_table.key) or pattern.fullmatch(source_table.name)
                            if match and match.lastindex and source_table.available:
                                years.append(int(match.group(1)))
                        if '{year}' in mapping.table_pattern and self.gateway.database.driver.name == 'sqlite':
                            partition_summary[mapping.id] = {
                                'available_partition_years': sorted(set(years)),
                                'timezone': mapping.timezone,
                            }
                        options.append({'sample_seconds': mapping.sample_seconds,
                                        'available_partition_years': sorted(set(years)), 'object_records_verified': False,
                                        'metric_ref': {'object_ref': object_ref, 'measurement_id': row['MEAS_ID'],
                                                       'measurement_object_type': row['OBJ_ID'], 'mapping_id': mapping.id,
                                                       'revision': revision},
                                        'tool': 'query_object_series', 'statistics': ['min', 'max', 'mean', 'count'],
                                        'data_source_selection': 'Explicit source_id when multiple sources exist; no silent merge'})
            metrics.append({'measurement_id': row['MEAS_ID'], 'name': label, 'definition': row.get('DESCR'),
                            'unit': unit, 'obsolete': obsolete, 'query_options': options,
                            'queryability': 'mapped_window_unverified' if options else 'not_mapped_or_obsolete',
                            'window_data_verified': False,
                            'source_evidence': {'table': self.schema + '.SG_SYS_MEAS_B',
                                                'key': {'OBJ_ID': row['OBJ_ID'], 'MEAS_ID': row['MEAS_ID']}},
                            'gaps': (['storage_measurement_scale_unverified'] if object_ref['object_type']=='storage_unit' else []) +
                                    ([] if unit else ['unit_not_confirmed']) +
                                    ([] if same_identity_domain else ['data_identity_domain_not_verified'])})
        check_source_revision(self.gateway, revision)
        overview = {}
        if partition_summary:
            overview['partition_summary'] = {
                'mappings': partition_summary, 'object_records_verified': False,
                'scope': '仅当前副本、本页指标的可读年分区。年份存在不证明对象有数。'
                         '缺少年份先核对一次分区状态，区分未连接和缺表，勿对同一缺失表重复取数。',
            }
        return {**overview, 'object': detail['object'], 'metrics': metrics, 'next_offset': page['next_offset'],
                'stable_ordering': page['stable_ordering'], 'definition_revision': revision,
                'limitations': ['Metric definition and adapter availability do not prove records in a requested window',
                               'Source units are preserved, not converted; no summability inferred']}

    def _validate_ref(self, metric_ref):
        if not isinstance(metric_ref, dict) or set(metric_ref) != {'object_ref', 'measurement_id', 'measurement_object_type', 'mapping_id', 'revision'}:
            raise ValueError('Use the complete discovered metric_ref')
        if self.metadata is None:
            raise SourceError('metadata_not_connected', 'Business metric definitions are not configured')
        if metric_ref['revision'] != self._revision():
            raise SourceError(
                'metric_revision_changed',
                '指标定义或映射已变更。请用原对象重新调用 list_object_metrics，核对单位和采样间隔后使用新的 metric_ref。',
            )
        page = self.list(metric_ref['object_ref'], limit=min(50, self.metadata.max_rows), measurement_id=metric_ref['measurement_id'])
        check_source_revision(self.gateway, metric_ref['revision'])
        valid = any(o['metric_ref'] == metric_ref for m in page['metrics'] for o in m['query_options'])
        if not valid:
            raise ValueError('Metric reference is not an active mapped definition for this object')
        return next(m for m in self.gateway.catalog.settings.database_series if m.id == metric_ref['mapping_id'])

    def sources(self, metric_ref, start_time, end_time):
        from grid_database.database.series import read_series
        mapping = self._validate_ref(metric_ref)
        data = read_series(self.gateway.database, mapping, metric_ref['object_ref']['object_id'],
                           metric_ref['measurement_id'], start_time, end_time,
                           max_points=100_000, timeout=30, discover_sources=True)
        return self._verified_discovery(data, metric_ref)

    def availability(self, metric_ref, start_year, end_year, source_id=None):
        from grid_database.database.availability import metric_availability
        mapping = self._validate_ref(metric_ref)
        data = metric_availability(self.gateway.database, mapping, metric_ref['object_ref']['object_id'],
                                   metric_ref['measurement_id'], start_year, end_year, source_id)
        return self._verified_discovery(data, metric_ref)

    def _verified_discovery(self, data, metric_ref):
        revision = metric_ref['revision']
        check_source_revision(self.gateway, revision)
        return {**data, 'source_revision': revision}

    def query(self, metric_ref, start_time, end_time, source_id=None, statistics=None,
              resolution='period', threshold=None, cache_mode='use', *, retain_invalid_points=False):
        revision = self._revision()
        self._validate_ref(metric_ref)
        check_source_revision(self.gateway, revision)
        response = self.gateway.query_database_series(mapping=metric_ref['mapping_id'],
            object_id=metric_ref['object_ref']['object_id'], measurement_id=metric_ref['measurement_id'],
            start_time=start_time, end_time=end_time, source_id=source_id, statistics=statistics,
            resolution=resolution, threshold=threshold, cache_mode=cache_mode,
            **({'retain_invalid_points': True} if retain_invalid_points else {}))

        check_source_revision(self.gateway, revision)
        if metric_ref['object_ref']['object_type']=='storage_unit' and response['status'] in {'ok','partial'}:
            response['status']='partial'
            response.setdefault('gaps',[]).append({'reason':'storage_measurement_scale_unverified',
                'message':'Raw storage values and source dictionary units are retained; scale and SOC fraction/percent calibration are not verified'})
        return response
