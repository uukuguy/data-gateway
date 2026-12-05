"""Small semantic catalog; no guessing of measurement names or units."""
import json
from pathlib import Path

from .contracts import Settings, StatisticsQuery
from .measurement import SourceError


class Catalog:
    def __init__(self, settings, root, config_path=None):
        self.settings = settings
        self.root = Path(root)
        self.config_path = Path(config_path).resolve() if config_path is not None else None
        self.datasets = {item.id: item for item in settings.datasets}

    @classmethod
    def from_file(cls, path):
        path = Path(path).resolve()
        return cls(Settings.model_validate_json(path.read_text(encoding='utf-8')), path.parent, config_path=path)

    def load(self, dataset):
        path = self.root / dataset.path
        if path.stat().st_size > self.settings.limits.max_local_bytes:
            raise SourceError('source_response_limit', 'Configured local source exceeds size limit')
        with path.open(encoding='utf-8') as handle:
            return json.load(handle)

    def query_capabilities(self, dataset):
        limits = self.settings.limits
        window = {'time_window': '[start_time,end_time)', 'timezone_required': True}
        if dataset.kind == 'timeseries':
            if dataset.backend == 'database':
                mapping = next(m for m in self.settings.database_series if m.id == dataset.database_mapping)
                native_step = mapping.sample_seconds / 60
            elif dataset.backend == 'measurement' and dataset.data_type not in {10, 11}:
                native_step = dataset.interval_minutes
            else:
                native_step = dataset.step_minutes
            statistics = ['min', 'max', 'mean', 'count', 'above_count', 'above_days']
            unsupported = {}
            if dataset.value_kind == 'energy' and dataset.semantics_confirmed:
                statistics.append('sum')
            else:
                unsupported['sum'] = 'Requires confirmed additive energy buckets; power samples cannot be summed as energy'
            return {
                'series': {'tool': 'get_operation_series', 'data_ref': dataset.id, **window,
                           'step_minutes': native_step if dataset.backend == 'database' else dataset.step_minutes, 'max_output_points': limits.max_output_points,
                           'output': 'raw source points with time, value and valid'},
                'statistics': {'tool': 'get_operation_statistics', 'data_ref': dataset.id, **window,
                               'request_container': 'queries', 'statistics': statistics,
                               'default_statistics': StatisticsQuery.model_fields['statistics'].get_default(call_default_factory=True), 'unsupported_statistics': unsupported,
                               'resolutions': ['period', 'hour', 'day', 'month'], 'input_step_minutes': native_step,
                               'definitions': {'min/max': 'value and earliest occurrence time',
                                               'mean': 'arithmetic mean of valid source samples, not daily energy',
                                               'sum': 'sum of confirmed additive energy buckets',
                                               'count': 'valid source sample count',
                                               'above_count': 'valid source samples strictly above threshold',
                                               'above_days': 'distinct Beijing dates with at least one sample above threshold'},
                               'threshold': {'required_for': ['above_count', 'above_days'], 'comparison': 'strictly_greater',
                                             'unit': dataset.unit, 'chosen_by': 'caller'},
                               'output': {'period': 'statistics dictionary', 'hour/day/month': 'period summary and grouped points',
                                          'quality': 'expected/valid/missing points and actual bucket windows'},
                               'limits': {'max_scan_points': limits.max_scan_points, 'max_output_points': limits.max_output_points,
                                          'max_batch_queries': limits.max_batch_queries, 'max_query_seconds': limits.max_query_seconds},
                               'cache_modes': ['use', 'refresh', 'bypass']}}
        if dataset.kind == 'records':
            return {'records': {'tool': 'query_operation_records', 'object_name': dataset.object_name,
                                'record_type': dataset.record_type, **window, 'pagination': ['limit', 'offset']}}
        if dataset.kind == 'snapshot':
            return {'snapshot': {'tool': 'get_network_snapshot', 'object_name': dataset.object_name,
                                 'required_time_parameter': 'at_time', 'timezone_required': True}}
        return {'documents': {'tool': 'search_operation_documents', 'object_name': dataset.object_name,
                              'required_text_parameter': 'query', 'pagination': ['limit', 'offset']}}

    def describe(self, dataset):
        operations = ['series', 'statistics'] if dataset.kind == 'timeseries' else [dataset.kind]
        return {'data_ref': dataset.id, 'kind': dataset.kind,
                'catalog_origin': 'gateway_configuration',
                'entry_role': 'unmapped_requirement' if dataset.backend == 'unavailable' else 'source_binding', 'object_name': dataset.object_name,
                'indicator': dataset.indicator, 'definition': dataset.definition, 'unit': dataset.unit,
                'template_ref': dataset.template_ref, 'metadata_source': dataset.metadata_source, 'data_revision': dataset.data_revision,
                'value_kind': dataset.value_kind, 'semantics_confirmed': dataset.semantics_confirmed,
                'origin': dataset.origin, 'availability': 'not_connected' if dataset.backend == 'unavailable' or (dataset.backend == 'measurement' and self.settings.measurement.mode == 'disabled') else 'configured_not_live_verified',
                'operations': operations, 'query_capabilities': self.query_capabilities(dataset),
                'business_semantics_ready': bool(dataset.semantics_confirmed and (dataset.kind != 'timeseries' or dataset.unit)),
                'live_data_verified': False,
                'source_step_minutes': self.query_capabilities(dataset)['statistics']['input_step_minutes'] if dataset.kind == 'timeseries' else None,
                'display_step_minutes': dataset.step_minutes if dataset.kind == 'timeseries' else None,
                'available_range': {'start': dataset.available_start, 'end': dataset.available_end},
                'source_interval_minutes': dataset.interval_minutes if dataset.backend == 'measurement' else None,
                'record_type': dataset.record_type, 'source_service': dataset.service if dataset.backend == 'measurement' else 'database' if dataset.backend == 'database' else None,
                'source_group': dataset.service_group}
