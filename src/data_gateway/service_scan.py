"""Independent provider-vs-MCP fact scan; no business mappings or model calls."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from jsonschema import validate
from pydantic import Field, model_validator

from .client import connect, LocalMCPClient
from .contracts import Settings, StrictModel
from .measurement import DubboDiagnosticTransport


class Probe(StrictModel):
    id: str = Field(min_length=1, pattern=r'^[A-Za-z0-9_-]+$')
    service: str
    method: str
    request: dict


class ScanConfig(StrictModel):
    schema_version: int = 1
    gateway_config: str
    mcp_url: str | None = None
    output_dir: str
    probes: list[Probe] = Field(default_factory=list)

    @model_validator(mode='after')
    def consistent(self):
        if self.schema_version != 1: raise ValueError('Unsupported scan config schema_version')
        if len({p.id for p in self.probes}) != len(self.probes): raise ValueError('Duplicate probe ids')
        return self


def align_facts(provider, capability, tools):
    expected = {(service, method): dto for service, methods in provider.items() for method, dto in methods.items()}
    observed = {};contract_gaps = []
    for service in (capability.get('data') or {}).get('services', []):
        for method in service['methods']:
            key = (service['service'], method['method'])
            if key in observed: contract_gaps.append({'method': '.'.join(key), 'reason': 'duplicate_mcp_entry'})
            observed[key] = method
            if not method.get('callable') or method.get('tool') not in tools:
                contract_gaps.append({'method': '.'.join(key), 'reason': 'no_callable_tool'})
            if not method.get('parameters') or not method.get('constraints'):
                contract_gaps.append({'method': '.'.join(key), 'reason': 'missing_parameter_contract'})
            if key in expected and expected[key] != method.get('request_class'):
                contract_gaps.append({'method': '.'.join(key), 'reason': 'request_dto_mismatch'})
    missing = ['.'.join(k) for k in sorted(expected.keys()-observed.keys())]
    extra = ['.'.join(k) for k in sorted(observed.keys()-expected.keys())]
    if not expected: contract_gaps.append({'reason': 'no_provider_methods_observed'})
    return {'aligned': not (missing or extra or contract_gaps), 'provider_methods': len(expected),
            'mcp_methods': len(observed), 'missing_in_mcp': missing, 'extra_in_mcp': extra,
            'contract_gaps': contract_gaps, 'business_data_verified': False}


def align_metadata(expected, actual):
    observed = {t['table']: t for t in ((actual or {}).get('data') or {}).get('tables', [])}
    missing = sorted(expected.keys()-observed.keys());extra = sorted(observed.keys()-expected.keys())
    differences = []
    for table in sorted(expected.keys() & observed.keys()):
        for field in ('row_count', 'sha256', 'columns', 'lookup_key_fields'):
            if expected[table].get(field) != observed[table].get(field):
                differences.append({'table': table, 'field': field, 'expected': expected[table].get(field),
                                    'observed': observed[table].get(field)})
    return {'aligned': not (missing or extra or differences), 'missing_in_mcp': missing,
            'extra_in_mcp': extra, 'differences': differences,
            'scope': '仅配置接入的元数据；不声明完整平台目录'}


def error_summary(error):
    if isinstance(error, BaseExceptionGroup):
        return '; '.join(error_summary(e) for e in error.exceptions)
    return f'{type(error).__name__}: {str(error)[:1000]}'


def save(path, value):
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n')
    temporary.replace(path)


async def scan(config_path, *, synchronize=True):
    config_path = Path(config_path).resolve();raw = config_path.read_bytes()
    config = ScanConfig.model_validate_json(raw)
    gateway_path = (config_path.parent/config.gateway_config).resolve()
    settings = Settings.model_validate_json(gateway_path.read_text())
    output = (config_path.parent/config.output_dir).resolve();output.mkdir(parents=True, exist_ok=True)
    # Every invocation replaces current report/facts, including failures; traces are per invocation.
    facts = {'schema_version': 1, 'scanned_at': datetime.now(timezone.utc).isoformat(),
             'status': 'failed', 'config_sha256': hashlib.sha256(raw).hexdigest(),
             'gateway_config_sha256': hashlib.sha256(gateway_path.read_bytes()).hexdigest(),
             'transport': 'http' if config.mcp_url else 'stdio',
             'provider_endpoint': {'host': settings.measurement.host, 'port': settings.measurement.port},
             'errors': [], 'probes': [], 'synchronization': {'enabled': synchronize, 'status': 'not_started'},
             'alignment': None, 'metadata': None, 'metadata_alignment': None, 'provider': None, 'mcp_capabilities': None,
             'interpretation': '服务方法对齐、元数据目录覆盖与样本数据可得性为独立事实；一次扫描不证明所有键或时段有数据。'}
    trace = output/'mcp-trace.jsonl';trace.write_text('')
    try:
        if settings.measurement.mode == 'disabled': raise ValueError('Provider is disabled in selected gateway config')
        # Independent direct provider observation, not derived from the MCP capability response.
        provider = await asyncio.to_thread(DubboDiagnosticTransport(settings.measurement).discover)
        facts['provider'] = provider
        expected_metadata = None
        if settings.source_metadata:
            from .source_metadata import CSVMetadataProvider
            snapshot = CSVMetadataProvider(settings.source_metadata, gateway_path.parent).snapshot()
            expected_metadata = {name: {k: v for k, v in table.items() if k != 'rows'} for name, table in snapshot.tables.items()}
            facts['configured_metadata'] = expected_metadata
        if synchronize:
            from .service_manifest import synchronize_manifest
            facts['synchronization'].update(synchronize_manifest(settings.measurement,gateway_path.parent,provider))
        else:
            facts['synchronization'].update(status='check_only')
        async with connect(gateway_path, config.mcp_url) as session:
            client = LocalMCPClient(session, trace)
            listing = await client.request('tools/list');tools = list(listing['tools'])
            while listing.get('nextCursor'):
                listing = await client.request('tools/list', {'cursor': listing['nextCursor']});tools.extend(listing['tools'])
            facts['mcp_tools'] = tools;by_name = {t['name']: t for t in tools}
            if 'discover_measurement_services' not in by_name:
                facts['alignment'] = align_facts(provider, {}, set(by_name))
                raise ValueError('MCP does not expose discover_measurement_services')
            cap = await client.request('tools/call', {'name': 'discover_measurement_services', 'arguments': {}})
            capability = cap['structuredContent'];facts['mcp_capabilities'] = capability
            validate(capability, by_name['discover_measurement_services']['outputSchema'])
            facts['alignment'] = align_facts(provider, capability, set(by_name))
            from .service_manifest import provider_identity
            expected_mode = 'scanned_manifest' if settings.measurement.discovery_manifest else 'live_provider'
            for field, expected in [('service_discovery', expected_mode), ('provider', provider_identity(settings.measurement))]:
                if capability.get('provenance', {}).get(field) != expected:
                    facts['alignment']['contract_gaps'].append({'reason': 'gateway_configuration_mismatch', 'field': field,
                        'expected': expected, 'observed': capability.get('provenance', {}).get(field)})
                    facts['alignment']['aligned'] = False
            if capability['status'] not in {'ok', 'partial'}: raise ValueError('MCP source capability discovery failed')
            # Check actual tools/list request contract, independently of method catalog annotations.
            native = by_name.get('query_measurement_history', {})
            schema = native.get('inputSchema') or {}
            fields = schema.get('properties', {})
            request = fields.get('request', {})
            if '$ref' in request:
                request = schema.get('$defs', {}).get(request['$ref'].split('/')[-1], {})
            contract_fields = {'ids', 'measType', 'startTime', 'endTime', 'dataType', 'dataSourceId', 'interval', 'timeSpace'}
            if not {'service', 'method', 'request'} <= fields.keys() or not contract_fields <= request.get('properties', {}).keys() or not native.get('outputSchema'):
                facts['alignment']['contract_gaps'].append({'reason': 'missing_native_tool_schema'})
                facts['alignment']['aligned'] = False
            if 'list_source_tables' in by_name:
                tables = await client.request('tools/call', {'name': 'list_source_tables', 'arguments': {'refresh': synchronize}})
                facts['metadata'] = tables.get('structuredContent')
            if expected_metadata is not None:
                facts['metadata_alignment'] = align_metadata(expected_metadata, facts['metadata'])
            for probe in config.probes:
                entry = {'id': probe.id, 'request': probe.model_dump(exclude={'id'})}
                try:
                    validate(entry['request'], native['inputSchema'])
                    returned = await client.request('tools/call', {'name': 'query_measurement_history', 'arguments': entry['request']})
                    value = returned.get('structuredContent')
                    if value is None: raise ValueError('MCP returned no structured source result')
                    validate(value, native['outputSchema'])
                    entry['result'] = value;entry['status'] = value['status']
                    entry['source_access'] = value['provenance'].get('source_access')
                    entry['record_count'] = (value.get('data') or {}).get('record_count', 0)
                except Exception as error:
                    entry.update(status='error', error=f'{type(error).__name__}: {str(error)[:500]}')
                facts['probes'].append(entry)
            aligned = facts['alignment']['aligned'] and (facts['metadata_alignment'] is None or facts['metadata_alignment']['aligned'])
            errors = any(p['status'] == 'error' for p in facts['probes'])
            metadata_ok = facts['metadata'] and facts['metadata']['status'] == 'ok'
            facts['status'] = 'failed' if not aligned or errors else 'passed_with_gaps' if not metadata_ok or any(p['status'] != 'ok' for p in facts['probes']) else 'passed'
    except Exception as error:
        facts['errors'].append(error_summary(error))
    save(output/'facts.json', facts)
    alignment = facts.get('alignment') or {}
    lines = ['# 数据服务事实扫描', '', f"扫描时间：{facts['scanned_at']}；状态：{facts['status']}。", '',
             f"提供者方法数：{alignment.get('provider_methods', 'unknown')}；MCP方法数：{alignment.get('mcp_methods', 'unknown')}；对齐：{alignment.get('aligned', False)}。", '',
             '## 同步动作', '', '```json', json.dumps(facts['synchronization'], ensure_ascii=False, indent=2), '```', '',
             '## 方法差异', '', '```json', json.dumps(alignment, ensure_ascii=False, indent=2), '```', '',
             '## 元数据对齐', '', '```json', json.dumps(facts['metadata_alignment'], ensure_ascii=False, indent=2), '```', '',
             '## 样本调用', '', '| 样本 | 返回状态 | 源访问 | 返回记录 |', '|---|---|---|---|']
    for p in facts['probes']:
        lines.append(f"| {p['id']} | {p['status']} | {(p.get('source_access') or {}).get('status', 'unknown')} | {p.get('record_count', 'unknown')} |")
    lines += ['', '## 局限与错误', '', facts['interpretation'], '', '元数据表及字段见facts.json的metadata，未接入表不推断为源平台无数据。样本记录不等于有效业务指标数。', *['- '+e for e in facts['errors']], '',
              '原始MCP请求/回应：mcp-trace.jsonl；完整独立源观察、schema、差异与样本：facts.json。', '']
    temp = output/'report.md.tmp';temp.write_text('\n'.join(lines));temp.replace(output/'report.md')
    return facts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--check-only', action='store_true', help='Only compare facts; do not publish service manifest or refresh metadata')
    args = parser.parse_args()
    facts = asyncio.run(scan(args.config, synchronize=not args.check_only))
    print(json.dumps({'status': facts['status'], 'synchronization': facts['synchronization'], 'alignment': facts['alignment'], 'metadata_alignment': facts['metadata_alignment'], 'errors': facts['errors']}, ensure_ascii=False))
    return int(facts['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
