#!/usr/bin/env python3
"""Build, validate, and accept the research synthetic suite through six published tools."""
import argparse
import asyncio
import json
import sys
import tempfile
import traceback
from pathlib import Path

from build_synthetic_suite import build, logical_sqlite, validate
from data_gateway.default_installation import sources
from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIRECTORY = ROOT / 'runtime/synthetic-grid-library/research-20261111'
REPORT = ROOT / 'docs/validation/synthetic-research-suite-20261111/report.json'
NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']
TOOLS = ['search_data_catalog', 'describe_data_table', 'find_business_objects', 'get_business_object', 'query_source_records', 'query_database_series']
PROFILE = 'research'
SEED = 20261028
ORIGIN = 'synthetic'
SOURCE_ID = 'synthetic-grid-library-v1'
MEASUREMENT_CANDIDATE = '21032001'
FALLBACK_OBJECT_ID = 'SYN-PROVINCE-0'
FALLBACK_MEASUREMENT_ID = 'LOAD_MW'
FALLBACK_SOURCE_ID = 'synthetic:baseline'
START = '2026-06-01T00:00:00+08:00'
END = '2026-06-02T00:00:00+08:00'
# find_business_objects publishes business kinds. Source code 0101 is that grid kind.
SOURCE_OBJECT_TYPE = '0101'


def log(message):
    print(message, file=sys.stderr, flush=True)


def nonempty(path):
    return path.exists() and any(path.iterdir())


def row_count(tool, data):
    if not isinstance(data, dict):
        return 0
    if tool == 'search_data_catalog':
        return len(data.get('tables') or [])
    if tool == 'describe_data_table':
        return len(data.get('columns') or []) or (1 if data.get('table_ref') else 0)
    if tool == 'find_business_objects':
        return len(data.get('objects') or [])
    if tool == 'get_business_object':
        return 1 if data.get('object') else 0
    if tool == 'query_source_records':
        return len(data.get('rows') or [])
    if tool == 'query_database_series':
        return len(data.get('points') or data.get('series') or [])
    return 0


def accepted(tool, response):
    if not isinstance(response, dict) or response.get('status') not in {'ok', 'partial'}:
        return False
    provenance = response.get('provenance') or {}
    if provenance.get('origin') != ORIGIN or provenance.get('source_notes') != NOTES:
        return False
    if provenance.get('source_instance') != SOURCE_ID:
        return False
    return row_count(tool, response.get('data')) > 0


def summarize(tool, response, **fields):
    provenance = response.get('provenance') if isinstance(response, dict) else None
    provenance = provenance or {}
    data = response.get('data') if isinstance(response, dict) else None
    item = {
        'tool': tool,
        'status': response.get('status') if isinstance(response, dict) else 'error',
        'origin': provenance.get('origin'),
        'source_instance': provenance.get('source_instance'),
        'row_count': row_count(tool, data if isinstance(data, dict) else None),
        'source_notes': provenance.get('source_notes'),
    }
    if not accepted(tool, response):
        gaps = response.get('gaps') if isinstance(response, dict) else None
        item['gaps'] = [
            {'reason': gap.get('reason'), 'message': gap.get('message')}
            for gap in (gaps or []) if isinstance(gap, dict)
        ]
    item.update(fields)
    return item


def published_object_type(mapping):
    """Map source object type 0101 to the only legal find_business_objects kind."""
    from grid_database.domain.business import OBJECTS
    if mapping.get('object_type') != SOURCE_OBJECT_TYPE:
        raise RuntimeError('first database_series object_type is not 0101')
    table = str(mapping.get('object_table') or '').rsplit('.', 1)[-1]
    kinds = [kind for kind, spec in OBJECTS.items() if spec[1] == table]
    if kinds != ['grid']:
        raise RuntimeError('source object type 0101 did not resolve to the published grid kind')
    return 'grid'


def named_measurement(response, attempted):
    found = []

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {'measurement_id', 'measurement', 'MEAS_ID', 'meas_id'} and isinstance(item, str) and item:
                    found.append(item)
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    if isinstance(response, dict):
        walk(response.get('gaps'))
        data = response.get('data')
        if isinstance(data, dict):
            walk(data)
    return next((item for item in found if item != attempted), None)


async def call(manager, name, arguments):
    from mcp.server.fastmcp.exceptions import ToolError
    try:
        result = await manager.runtime.call(name, arguments)
    except ToolError as exc:
        return {'status': 'error', 'data': None, 'gaps': [{'reason': 'tool_error', 'message': str(exc)}], 'provenance': {}}
    response = getattr(result, 'structuredContent', None)
    if not isinstance(response, dict):
        return {'status': 'error', 'data': None, 'gaps': [{'reason': 'tool_error', 'message': 'Tool returned no structured result'}], 'provenance': {}}
    return response


def series_arguments(mapping_id, object_id, measurement_id, source_id):
    arguments = {
        'mapping': mapping_id,
        'object_id': object_id,
        'measurement_id': measurement_id,
        'start_time': START,
        'end_time': END,
    }
    if source_id:
        arguments['source_id'] = source_id
    return arguments


async def measurement_from_discovery(manager, object_ref, mapping_id):
    """Return a measurement discover_metric_sources shows has samples, or none."""
    offset = 0
    while offset is not None:
        listed = await call(manager, 'list_object_metrics', {'object_ref': object_ref, 'limit': 50, 'offset': offset})
        data = listed.get('data') if isinstance(listed.get('data'), dict) else {}
        for metric in data.get('metrics') or []:
            for option in metric.get('query_options') or []:
                metric_ref = option.get('metric_ref') or {}
                if metric_ref.get('mapping_id') != mapping_id or not metric_ref.get('measurement_id'):
                    continue
                discovered = await call(manager, 'discover_metric_sources', {
                    'metric_ref': metric_ref, 'start_time': START, 'end_time': END,
                })
                sources = []
                if isinstance(discovered.get('data'), dict):
                    sources = discovered['data'].get('sources') or []
                usable = [item for item in sources if isinstance(item, dict) and ((item.get('non_null_records') or 0) > 0 or (item.get('sample_records') or 0) > 0)]
                if not usable:
                    continue
                named = named_measurement(discovered, MEASUREMENT_CANDIDATE) or metric_ref['measurement_id']
                return named, usable[0].get('source_id')
        offset = data.get('next_offset') if listed.get('status') in {'ok', 'partial'} else None
    return None, None


async def query_series(manager, mapping_id, object_id, object_ref):
    measurement_id = MEASUREMENT_CANDIDATE
    response = await call(manager, 'query_database_series', series_arguments(mapping_id, object_id, measurement_id, None))
    if accepted('query_database_series', response):
        return response, object_id, measurement_id
    # 21032001 gaps on this suite. Keep a sample-backed discovery id; do not replace it with the fallback.
    replacement, source_id = await measurement_from_discovery(manager, object_ref, mapping_id)
    if replacement:
        response = await call(manager, 'query_database_series', series_arguments(mapping_id, object_id, replacement, source_id))
        return response, object_id, replacement
    named = named_measurement(response, measurement_id)
    if named:
        response = await call(manager, 'query_database_series', series_arguments(mapping_id, object_id, named, None))
        if accepted('query_database_series', response):
            return response, object_id, named
    # Discovery did not name a measurement that has samples. Minute rows are on the synthetic province.
    object_id = FALLBACK_OBJECT_ID
    measurement_id = FALLBACK_MEASUREMENT_ID
    response = await call(manager, 'query_database_series', series_arguments(mapping_id, object_id, measurement_id, FALLBACK_SOURCE_ID))
    return response, object_id, measurement_id


async def exercise(directory, series):
    mapping = series[0]
    kind = published_object_type(mapping)
    if 'main.' in json.dumps(series):
        raise RuntimeError('database_series still contains main. schema prefixes')
    config = {
        'data_backend': 'database',
        'database': {
            'driver': 'sqlite',
            'origin': ORIGIN,
            'source_id': SOURCE_ID,
            'schemas': ['SG_DATACENTER'],
            'data_path': str((directory / 'data.sqlite').resolve()),
            'metadata_path': str((directory / 'metadata.sqlite').resolve()),
        },
        'measurement': {'mode': 'disabled'},
        'limits': {'cache_path': None},
        'toolset_sources': [path for path in sources() if not Path(path).stem.startswith('epri_')],
        'database_series': series,
    }
    items = []
    with tempfile.TemporaryDirectory(prefix='synthetic-research-gateway-') as tmp:
        root = Path(tmp)
        state = root / 'state'
        path = root / 'gateway.json'
        path.write_text(json.dumps(config, ensure_ascii=False))
        host = InstanceContext.from_file(path)
        manager = ToolsetManagement(host, state)
        searched = await call(manager, 'search_data_catalog', {})
        tables = (searched.get('data') or {}).get('tables') if isinstance(searched.get('data'), dict) else None
        table = tables[0].get('table_ref') if tables else None
        items.append(summarize('search_data_catalog', searched, table=table))
        described = await call(manager, 'describe_data_table', {'table': table}) if table else {'status': 'error', 'data': None, 'gaps': [{'reason': 'not_called', 'message': 'search_data_catalog returned no table'}], 'provenance': {}}
        items.append(summarize('describe_data_table', described, table=table))
        found = await call(manager, 'find_business_objects', {'object_type': kind})
        objects = (found.get('data') or {}).get('objects') if isinstance(found.get('data'), dict) else None
        object_ref = objects[0].get('object_ref') if objects else None
        object_id = object_ref.get('object_id') if isinstance(object_ref, dict) else None
        items.append(summarize('find_business_objects', found, object_type=kind, source_object_type=SOURCE_OBJECT_TYPE, object_id=object_id))
        loaded = await call(manager, 'get_business_object', {'object_ref': object_ref}) if isinstance(object_ref, dict) else {'status': 'error', 'data': None, 'gaps': [{'reason': 'not_called', 'message': 'find_business_objects returned no object'}], 'provenance': {}}
        items.append(summarize('get_business_object', loaded, object_id=object_id))
        records = await call(manager, 'query_source_records', {'table': table}) if table else {'status': 'error', 'data': None, 'gaps': [{'reason': 'not_called', 'message': 'search_data_catalog returned no table'}], 'provenance': {}}
        items.append(summarize('query_source_records', records, table=table))
        if object_id and isinstance(object_ref, dict):
            series_response, series_object_id, measurement_id = await query_series(manager, mapping['id'], object_id, object_ref)
        else:
            series_response = {'status': 'error', 'data': None, 'gaps': [{'reason': 'not_called', 'message': 'find_business_objects returned no object id'}], 'provenance': {}}
            series_object_id, measurement_id = object_id, None
        items.append(summarize('query_database_series', series_response, mapping=mapping['id'], object_id=series_object_id, measurement_id=measurement_id))
    return items


def hashes(directory):
    return {
        'metadata.sqlite': logical_sqlite(directory / 'metadata.sqlite'),
        'data.sqlite': logical_sqlite(directory / 'data.sqlite'),
    }


def blank_report(directory, parameters=None, error=None):
    report = {
        'status': 'failed',
        'directory': str(directory),
        'profile': PROFILE,
        'seed': SEED,
        'origin': ORIGIN,
        'source_id': SOURCE_ID,
        'source_notes': [],
        'parameters': parameters,
        'logical_hashes': {},
        'tools': [],
    }
    if error:
        report['error'] = error
    return report


def write_report(report):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    REPORT.write_text(text)
    print(text, flush=True)


def finish(report):
    passed = (
        isinstance(report.get('parameters'), dict)
        and report['parameters'].get('profile') == PROFILE
        and report['parameters'].get('seed') == SEED
        and [item['tool'] for item in report['tools']] == TOOLS
        and all(
            item.get('status') in {'ok', 'partial'}
            and item.get('origin') == ORIGIN
            and item.get('source_instance') == SOURCE_ID
            and item.get('source_notes') == NOTES
            and item.get('row_count', 0) > 0
            for item in report['tools']
        )
        and all(report.get('logical_hashes', {}).get(name) for name in ('metadata.sqlite', 'data.sqlite'))
    )
    report['status'] = 'passed' if passed else 'failed'
    if passed:
        report['source_notes'] = NOTES
        report.pop('error', None)
        for item in report['tools']:
            item.pop('gaps', None)
    write_report(report)
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument('--reuse-validated', action='store_true')
    args = parser.parse_args()
    directory = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    directory = directory.resolve()
    if directory.is_symlink() or (nonempty(directory) and not args.reuse_validated):
        write_report(blank_report(directory, error='output directory exists and is not empty'))
        return 1
    try:
        if args.reuse_validated and nonempty(directory):
            log('reusing validated suite')
            manifest = json.loads((directory / 'manifest.json').read_text())
        else:
            log('building research suite')
            build(directory, profile=PROFILE, seed=SEED)
            log('validating research suite')
            manifest = validate(directory)
        parameters = manifest.get('parameters')
        suite = json.loads((directory / 'gateway.json').read_text())
        series = suite.get('database_series') or []
        if not series:
            raise RuntimeError('suite gateway.json has no database_series')
        log('calling published tools')
        tools = asyncio.run(exercise(directory, series))
        log('hashing sqlite files')
        logical = hashes(directory)
        report = {
            'status': 'failed',
            'directory': str(directory),
            'profile': PROFILE,
            'seed': SEED,
            'origin': ORIGIN,
            'source_id': SOURCE_ID,
            'source_notes': [],
            'parameters': parameters,
            'logical_hashes': logical,
            'tools': tools,
        }
        return finish(report)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        report = blank_report(directory, error=f'{type(exc).__name__}: {exc}')
        try:
            if (directory / 'metadata.sqlite').is_file() and (directory / 'data.sqlite').is_file():
                report['logical_hashes'] = hashes(directory)
        except Exception as hash_error:
            report['error'] += f'; hash {type(hash_error).__name__}: {hash_error}'
        write_report(report)
        return 1


if __name__ == '__main__':
    sys.exit(main())
