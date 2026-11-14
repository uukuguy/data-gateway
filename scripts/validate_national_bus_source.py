#!/usr/bin/env python3
"""Opt-in national-source model verification. Run on site; records stay in evidence_dir."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = next((p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').exists()), Path(__file__).resolve().parent)
sys.path.insert(0, str(ROOT / 'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.source import JavaBridge, ModelReader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--java', required=True)
    parser.add_argument('--classpath', required=True)
    parser.add_argument('--cwd', required=True)
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    calls = []
    with JavaBridge([args.java, '-cp', args.classpath, 'NationalBusReadBridge'], cwd=args.cwd) as bridge:
        def call(request, timeout):
            start = time.perf_counter()
            envelope = bridge.call(request, timeout)
            evidence = args.evidence_dir / f'call-{len(calls) + 1}.json'
            evidence.write_text(json.dumps({'request': request, 'response': envelope}, ensure_ascii=False))
            evidence.chmod(0o600)
            calls.append({'service': request['service'], 'table': request['params']['tableName'],
                          'elapsed_seconds': round(time.perf_counter() - start, 4)})
            return envelope
        reader = ModelReader(call)
        gen = 'dcloud.model.dev.GenerateDevModel'
        con = 'dcloud.model.common.ConModel'
        columns = ['ID', 'NAME', 'ST_ID']
        sample = reader.query(gen, 'SG_DEV_GENERATOR_B', columns, page_size=3, timeout_seconds=20)
        if not sample['rows']:
            raise RuntimeError('National model returned no seed objects; no intranet fallback is permitted')
        seed, codes = sample['rows'][0], sample['codes'][0]
        station_id = codes['ST_ID'] or seed['ST_ID']
        plant = reader.query(con, 'SG_CON_PLANT_B', ['ID', 'NAME'], filters={'ID': station_id}, page_size=1)
        resolved = reader.query(gen, 'SG_DEV_GENERATOR_B', columns,
                                filters={'ST_ID': station_id, 'NAME': seed['NAME']}, page_size=3)
        exact = reader.query(gen, 'SG_DEV_GENERATOR_B', columns, filters={'ID': codes['ID'] or seed['ID']}, page_size=1)
        checks = {'station_unique': plant['reported_count'] == 1,
                  'device_unique': resolved['reported_count'] == 1,
                  'device_id_matches': bool(resolved['rows']) and resolved['codes'][0]['ID'] == codes['ID'],
                  'station_relation_matches': bool(resolved['rows']) and resolved['codes'][0]['ST_ID'] == station_id,
                  'exact_name_matches': bool(exact['rows']) and exact['rows'][0]['NAME'] == seed['NAME'],
                  'chinese_name_preserved': any(ord(c) > 127 for c in seed['NAME'])}
        report = {'environment': 'national_live_source', 'input_values_origin': 'national_source_returned_records',
                  'intranet_values_used': False, 'source_calls': len(calls), 'one_persistent_sdk_process': True,
                  'checks': checks, 'passed': all(checks.values()), 'calls': calls,
                  'scope': 'Python model adapter + Java bridge; not MCP, LLM, measurement or large-source performance acceptance.'}
        (args.evidence_dir / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report, indent=2))
        if not report['passed']:
            raise SystemExit(1)


if __name__ == '__main__':
    main()
