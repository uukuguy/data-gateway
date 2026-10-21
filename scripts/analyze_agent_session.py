#!/usr/bin/env python3
"""Application-side acceptance calculations over recorded MCP outputs only.

This rechecks one agent-selected test session; it is neither a gateway tool nor
an autonomous planner, and makes no claims about actual national grid data.
"""
import argparse
from datetime import datetime, timedelta
import json
import math
from pathlib import Path


def full_input(row, metadata):
    response = row['result']
    trace, quality = response['provenance'], response.get('calculation') or {}
    declared = metadata.get(row['query']['data_ref'])
    if not declared or not declared['business_semantics_ready']:
        raise ValueError('Business semantics are unconfirmed')
    if response['status'] != 'ok' or quality.get('coverage') != 'complete':
        raise ValueError('Complete inputs are required for comparison')
    if any(trace.get(k) != declared.get(k) for k in ('data_ref', 'object_name', 'indicator', 'unit', 'origin')):
        raise ValueError('MCP output identity differs from discovery')
    data = response['data']
    return data.get('summary', data)


def comparable(left, right):
    a, b = left['result']['provenance'], right['result']['provenance']
    if any(a.get(k) != b.get(k) for k in ('data_ref', 'object_name', 'indicator', 'unit', 'origin')):
        raise ValueError('Comparison requires the same object, indicator, unit and origin')
    duration = lambda r: datetime.fromisoformat(r['query']['end_time']) - datetime.fromisoformat(r['query']['start_time'])
    if duration(left) != duration(right):
        raise ValueError('Comparison windows have unequal duration')


def analyze(root):
    read = lambda name: json.loads((root / name).read_text(encoding='utf-8'))
    discovery = read('synthetic-discovery.json')['data']['structuredContent']['data']
    metadata = {m['data_ref']: m for m in discovery}
    rows = read('analysis-results.json')['structuredContent']['data']
    current, prior = full_input(rows[0], metadata), full_input(rows[1], metadata)
    energy, prior_energy = full_input(rows[2], metadata), full_input(rows[3], metadata)
    comparable(rows[0], rows[1])
    comparable(rows[2], rows[3])
    a, b = full_input(rows[4], metadata), full_input(rows[5], metadata)
    checks = []
    def check(name, passed):
        checks.append({'name': name, 'passed': bool(passed)})
    check('selected_scope_is_explicitly_synthetic', metadata['sim.national.load']['origin'] == 'synthetic')
    check('load_unit_MW_and_energy_unit_MWh', metadata['sim.national.load']['unit'] == 'MW' and metadata['sim.national.energy']['unit'] == 'MWh')
    decisions = read('decisions.json')
    check('other_scope_unit_unknown_and_generation_excluded',
          {d['data_ref'] for d in decisions['excluded']} == {'sim.other.load', 'sim.unknown.load', 'sim.generation.energy'})
    threshold_row = read('threshold-results.json')['structuredContent']['data'][0]
    threshold = full_input(threshold_row, metadata)
    baseline = prior['max']['value']
    check('threshold_derived_from_prior_season_result', threshold_row['query']['threshold'] == baseline)
    points = []
    for line in (root / 'raw-session-results.jsonl').read_text(encoding='utf-8').splitlines():
        returned = json.loads(line)
        response = returned['result']['structuredContent']
        check('raw_' + returned['id'] + '_complete', returned['ok'] and response['status'] == 'ok' and response['calculation']['coverage'] == 'complete')
        check('raw_' + returned['id'] + '_same_identity', all(response['provenance'][k] == rows[0]['result']['provenance'][k]
                                                              for k in ('data_ref', 'object_name', 'indicator', 'unit', 'origin')))
        points.extend(response['data']['points'])
    points.sort(key=lambda p: p['time'])
    start, end = (datetime.fromisoformat(rows[0]['query'][k]) for k in ('start_time', 'end_time'))
    step = metadata['sim.national.load']['query_capabilities']['series']['step_minutes']
    expected = int((end - start).total_seconds() / (step * 60))
    check('raw_covers_every_expected_timestamp', len(points) == expected and
          all(p['valid'] and datetime.fromisoformat(p['time']) == start + timedelta(minutes=i * step) for i, p in enumerate(points)))
    check('raw_extrema_match_gateway_summary', max(p['value'] for p in points) == current['max']['value'] and
          min(p['value'] for p in points) == current['min']['value'])
    check('raw_mean_matches_gateway_summary', math.isclose(math.fsum(p['value'] for p in points) / len(points), current['mean']))
    records, running_max = [], baseline
    above = []
    for point in points:
        if point['value'] > baseline:
            above.append(point)
        if point['value'] > running_max:
            records.append({'time': point['time'], 'value': point['value']})
            running_max = point['value']
    check('fixed_threshold_sample_count_matches_raw', threshold['above_count'] == len(above))
    check('fixed_threshold_days_match_raw', threshold['above_days'] == len({p['time'][:10] for p in above}))
    check('record_raises_are_not_threshold_exceedance_count', len(records) < len(above))
    daily_energy = rows[2]['result']['data']['points']
    daily_load = rows[0]['result']['data']['points']
    check('daily_energy_sums_to_period_energy', math.isclose(math.fsum(p['statistics']['sum'] for p in daily_energy), energy['sum']))
    check('daily_windows_match_load_and_energy', [(p['window_start'], p['window_end']) for p in daily_load] ==
                                                 [(p['window_start'], p['window_end']) for p in daily_energy])
    peak_sum = a['max']['value'] + b['max']['value']
    check('noncoincident_province_peaks_not_national_peak', peak_sum > current['max']['value'] and a['max']['time'] != b['max']['time'])
    gap_specs = [(6, 'partial', 'insufficient_coverage'), (7, 'unavailable', 'no_records'),
                 (8, 'partial', 'insufficient_coverage'), (9, 'partial', 'metadata_unconfirmed'), (10, 'error', 'source_read_error')]
    gaps = []
    for index, status, reason in gap_specs:
        item = rows[index]['result']
        check('request_' + str(index) + '_keeps_gap', item['status'] == status and reason in [g['reason'] for g in item['gaps']])
        gaps.append({'request_index': index, 'data_ref': rows[index]['query']['data_ref'], 'status': item['status'],
                     'gaps': item['gaps'], 'application_use': 'excluded from complete-period conclusions'})
    for index in (6, 8, 9, 10):
        try:
            full_input(rows[index], metadata)
        except ValueError:
            check('request_' + str(index) + '_blocked_for_complete_comparison', True)
        else:
            check('request_' + str(index) + '_blocked_for_complete_comparison', False)
    source_rows = read('source-results.json')['structuredContent']['data']
    check('actual_mapping_not_replaced_by_synthetic_conclusion', all(r['result']['status'] == 'unavailable' for r in source_rows))
    metrics = {'current_peak': current['max']['value'], 'current_peak_time': current['max']['time'],
               'current_mean_sample_load': current['mean'], 'prior_peak': baseline,
               'peak_yoy_percent': (current['max']['value'] / baseline - 1) * 100,
               'energy_MWh': energy['sum'], 'prior_energy_MWh': prior_energy['sum'],
               'energy_yoy_percent': (energy['sum'] / prior_energy['sum'] - 1) * 100,
               'mean_daily_energy_MWh': energy['sum'] / len(daily_energy), 'daily_groups': len(daily_load),
               'daily_peak_valley_differences_MW': [p['statistics']['max']['value'] - p['statistics']['min']['value'] for p in daily_load],
               'province_peak_sum': peak_sum, 'above_prior_season_peak_samples': len(above),
               'above_prior_season_peak_days': threshold['above_days'], 'strict_record_raises': records,
               'strict_record_raise_count': len(records)}
    return {'status': 'passed' if all(c['passed'] for c in checks) else 'failed', 'origin': 'synthetic',
            'actor': 'Original decisions: Codex using the local MCP client; this script rechecks or replays recorded decisions',
            'real_national_analysis_validated': False, 'capstone_project_validated': False,
            'all_history_record_supported': False,
            'record_baseline': 'Only the explicitly selected complete 2025 summer window; incomplete multi-year baseline excluded',
            'checks': checks, 'metrics': metrics, 'gaps': gaps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-dir', type=Path, default=Path('docs/validation/agent-demand-session'))
    parser.add_argument('--output-dir', type=Path, default=Path('docs/validation/agent-demand-session'))
    args = parser.parse_args()
    facts = analyze(args.evidence_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / 'facts.json').write_text(json.dumps(facts, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    m = facts['metrics']
    lines = ['# 智能体代入的MCP数据请求验收', '',
             '用户任务：今夏全国用电情况分析。执行者为Codex；本地MCP client完成发现、调用与记录。',
             '以下数值均为全国合成范围（两个虚构省）的验证结果。真实全国映射未接入，capstone项目未参与本次执行。', '',
             f"验收窗口：2026-06-01至2026-09-01；同比窗口为2025年同一期间。均为本次明确的示范口径。",
             f"检查：{sum(c['passed'] for c in facts['checks'])}/{len(facts['checks'])}通过。", '',
             '| 应用数据需求 | 从MCP取得的输入及验证 |', '|---|---|',
             f"| 本期负荷 | 最大{m['current_peak']} MW，时刻{m['current_peak_time']}；{m['daily_groups']}个完整日组 |",
             f"| 本期用电量 | {m['energy_MWh']} MWh；日累计之和与期间总量一致 |",
             f"| 同期比较 | 同口径最大负荷、电量均增长{m['energy_yoy_percent']:.2f}%（合成） |",
             f"| 不同时峰值 | 两省各自峰值之和{m['province_peak_sum']} MW，大于同一时刻全国合成峰值；不得替代 |",
             f"| 指定基准记录比较 | 以2025年夏季最大{m['prior_peak']} MW为起点，逐样本严格抬升{m['strict_record_raise_count']}次 |",
             f"| 固定阈值 | 超过同一基准的样本{m['above_prior_season_peak_samples']}个、日期{m['above_prior_season_peak_days']}个，与逐次抬升次数不同 |", '',
             '多年基准不完整，因此不支持“全部历史创新高”的断言。原始序列按发现的输出限额拆为两次查询，计算位于应用验收脚本，未新增专题网关工具。', '',
             '缺口分别保留：多年覆盖不足、缺失历史期间、部分日期缺测、未知语义、源读取失败。已取得的完整同口径输入可继续计算，缺口不以零补齐。', '',
             '证据：decisions.json记录任务口径、选择与排除依据；*-requests.json及raw-requests.jsonl记录请求；*-results.json及raw-session-results.jsonl记录实际回应；*-trace.jsonl为客户端显式MCP调用轨迹。',
             '此脚本仅根据MCP发现与返回文件复核计算，不读取合成源JSON。自动重放执行既定决策，不代表重新完成了自然语言理解。重建场景、重新调用和复核步骤见离线验收说明。', '']
    lines += ['[单文件图表回答](今夏用电分析.html) · [离线验收与研发网复测说明](../../离线智能体验收与研发网复测.md)', '']
    (args.output_dir / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'status': facts['status'], 'checks': len(facts['checks']), 'metrics': {k:v for k,v in m.items() if k not in {'daily_peak_valley_differences_MW','strict_record_raises'}}}, ensure_ascii=False))
    return 0 if facts['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
