#!/usr/bin/env python3
"""Build deterministic, isolated synthetic data for an agent's MCP acceptance session."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path


def build(root):
    root.mkdir(parents=True, exist_ok=True)
    national, energy, a, b = [], [], [], []
    for year, days, scale in [(2024, 7, 9), (2025, 92, 10), (2026, 92, 11)]:
        start = datetime(year, 6, 1, tzinfo=timezone(timedelta(hours=8)))
        for index in range(days * 96):
            day, slot = divmod(index, 96)
            stamp = (start + timedelta(minutes=index * 15)).isoformat()
            va = (400 + day % 7 * 10 + (200 if slot == 56 else 0)) * scale
            vb = (300 + day % 5 * 10 + (240 if slot == 80 else 0)) * scale
            point = {'time': stamp, 'value': va + vb, 'valid': True}
            national.append(point)
            energy.append({**point, 'value': (va + vb) / 4})
            if year == 2026:
                a.append({**point, 'value': va})
                b.append({**point, 'value': vb})
    current = [p for p in national if p['time'].startswith('2026')]
    files = {'conflict.json': current + [{**current[0], 'value': current[0]['value'] + 1}], 'national.json': national, 'energy.json': energy, 'a.json': a, 'b.json': b,
             'other.json': [{**p, 'value': p['value'] / 1000} for p in current],
             'generation.json': [{**p, 'value': p['value'] * 1.05} for p in energy],
             'partial.json': [p for p in current if p['time'][:10] in {'2026-06-01', '2026-08-31'}]}
    hashes = {}
    for name, points in files.items():
        payload = json.dumps(points, ensure_ascii=False, separators=(',', ':')) + '\n'
        (root / name).write_text(payload, encoding='utf-8')
        hashes[name] = {'sha256': hashlib.sha256(payload.encode()).hexdigest(), 'points': len(points)}
    datasets = []
    def register(ref, object_name, indicator, unit, kind, path, definition, confirmed=True, aliases=None):
        datasets.append({'id': ref, 'object_name': object_name, 'indicator': indicator, 'unit': unit,
            'value_kind': kind, 'path': path, 'definition': definition, 'aliases': aliases or [],
            'origin': 'synthetic', 'backend': 'local', 'semantics_confirmed': confirmed,
            'step_minutes': 15, 'data_revision': 'agent-fixture-v1',
            'metadata_source': 'deterministic synthetic fixture; not actual national grid data'})
    register('sim.national.load', '全国合成范围', '用电负荷', 'MW', 'power', 'national.json',
             '合成范围仅由省甲与省乙组成，负荷为同一时刻两省负荷之和。2025/2026年6—8月完整，2024年只有6月前7天。', aliases=['全国', '合成负荷'])
    register('sim.national.energy', '全国合成范围', '用电量', 'MWh', 'energy', 'energy.json',
             '与全国合成范围负荷对应的15分钟增量电量，可相加；非累计电表读数。')
    register('sim.province_a.load', '省甲合成范围', '用电负荷', 'MW', 'power', 'a.json', '合成省甲，2026年6—8月完整，峰值在14时。')
    register('sim.province_b.load', '省乙合成范围', '用电负荷', 'MW', 'power', 'b.json', '合成省乙，2026年6—8月完整，峰值在20时。')
    register('sim.other.load', '另一口径对象（合成）', '用电负荷', 'GW', 'power', 'other.json', '另一对象口径及单位，不能与全国合成范围直接比较。')
    register('sim.unknown.load', '待核实对象（合成）', '用电负荷（口径未核实）', None, 'power', 'national.json', '仅有未知含义样本，不可按业务负荷使用。', False)
    register('sim.generation.energy', '全国合成范围', '发电量', 'MWh', 'energy', 'generation.json', '合成发电量，与用电量不同；不作为用电量替代。')
    register('sim.partial.load', '缺测测试电网（合成）', '用电负荷', 'MW', 'power', 'partial.json', '2026年6—8月仅首日与末日有数，其余缺测。')
    register('sim.conflict.load', '冲突测试电网（合成）', '用电负荷', 'MW', 'power', 'conflict.json', '首个时间戳有两个不同值，用于重复冲突检查。')
    register('sim.broken.load', '故障测试电网（合成）', '用电负荷', 'MW', 'power', 'intentionally-missing.json', '故意缺失本地源文件，用于验证error与unavailable的区别。')
    (root / 'gateway.json').write_text(json.dumps({'measurement': {'mode': 'disabled'}, 'datasets': datasets, 'toolset_sources': ['python:data_gateway.grid_toolsets:load'] + [str(Path(__import__('data_gateway').__file__).parent / 'assets/toolsets/examples' / (name + '.json')) for name in ('catalog', 'series', 'snapshot')]}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    manifest = {'origin': 'synthetic', 'version': 1, 'current_window': ['2026-06-01', '2026-09-01'],
                'comparison_window': ['2025-06-01', '2025-09-01'], 'files': hashes,
                'oracle': {'count': len(current), 'max': max(p['value'] for p in current), 'min': min(p['value'] for p in current), 'energy_mwh': sum(p['value'] for p in current) / 4},
                'scope': 'two fictional provinces; not actual national grid data',
                'cases': ['period_comparison', 'scope_ambiguity', 'unit_mismatch', 'unconfirmed_metadata',
                          'partial_history', 'missing_period', 'source_failure', 'noncoincident_peaks']}
    (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=Path('tmp/agent-fixture'))
    args = parser.parse_args()
    manifest = build(args.output_dir)
    print(json.dumps({'config': str(args.output_dir / 'gateway.json'), 'origin': manifest['origin'], 'cases': manifest['cases']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
