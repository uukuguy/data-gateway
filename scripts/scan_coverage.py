#!/usr/bin/env python3
"""Rebuild reviewed question/data mappings and local evidence; no remote calls."""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
COVERAGE = {'candidate': '基础数据路径候选', 'partial': '部分原料路径待补', 'missing': '未找到所需原料接口'}
MAPPING = {'not_connected': '未接入', 'metadata_unconfirmed': '元数据未确认', 'source_disabled': '量测访问已关闭',
           'synthetic_only': '合成测试数据', 'recorded_sample_only': '离线历史样本',
           'configured_not_verified': '已登记，未验证请求覆盖'}
ENVIRONMENT = {'unknown': '未验证', 'empty': '测试样本空', 'partial': '测试数据部分覆盖', 'verified': '指定范围已验证'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_ids(items, label):
    ids = [item['id'] for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError(f'{label}: duplicate id')
    return set(ids)


def observe(path, root):
    file = root / path
    if not file.is_file():
        return {'path': path, 'status': 'missing'}
    observation = {'path': path, 'sha256': digest(file)}
    try:
        record = json.loads(file.read_text(encoding='utf-8-sig'))
        if 'series' in record and 'statistics' in record:
            series, statistics = record['series'], record['statistics']
            # Read current batches as well as the dated source evidence already stored here.
            if isinstance(statistics.get('data'), list):
                statistics = (statistics['data'] or [{}])[0].get('result', {})
            observation.update(status=series['status'], checked_at=series.get('provenance', {}).get('queried_at'),
                               request=series.get('provenance'), valid_points=(series.get('calculation') or {}).get('valid_points'),
                               statistic_points=(statistics.get('calculation') or {}).get('valid_points'), evidence_type='gateway_mcp')
        else:
            observation.update(status=record['status'], checked_at=record.get('checkedAt'),
                               request=record.get('request'),
                               valid_points=record.get('summary', {}).get('valueCount'),
                               source_code=record.get('response', {}).get('code'))
    except (ValueError, KeyError, TypeError, AttributeError):
        observation['status'] = 'invalid_evidence'
    return observation


def mapping_status(dataset, settings):
    if dataset.get('backend', 'unavailable') == 'unavailable':
        return 'not_connected'
    if dataset.get('origin') == 'synthetic':
        return 'synthetic_only'
    if dataset.get('origin') == 'recorded_sample':
        return 'recorded_sample_only'
    if dataset.get('backend') == 'measurement' and settings.get('measurement', {}).get('mode', 'disabled') == 'disabled':
        return 'source_disabled'
    if not dataset.get('semantics_confirmed', False):
        return 'metadata_unconfirmed'
    return 'configured_not_verified'


def evaluate(catalog, root, gateway_config=None):
    if catalog.get('schema_version') != 1:
        raise ValueError('unsupported schema_version')
    result = copy.deepcopy(catalog)
    questions, services = result['questions'], result['services']
    unique_ids(questions, 'questions')
    service_ids = unique_ids(services, 'services')
    source_ids = unique_ids(result['sources'], 'sources')
    for question in questions:
        if question['source'] not in source_ids:
            raise ValueError(f"{question['id']}: unknown source")
        if set(question['services']) - service_ids:
            raise ValueError(f"{question['id']}: unknown service")
        if question['service_coverage'] not in COVERAGE:
            raise ValueError(f"{question['id']}: invalid coverage")
        if type(question['priority']) is not int or question['priority'] not in {1, 2, 3}:
            raise ValueError(f"{question['id']}: invalid priority")
        for field in ('question', 'application_derivation', 'required_data', 'assessment'):
            if not isinstance(question[field], str) or not question[field].strip():
                raise ValueError(f"{question['id']}: missing {field}")
        env = question['environment']
        if env['status'] not in ENVIRONMENT:
            raise ValueError(f"{question['id']}: invalid environment status")
        if env['status'] == 'verified' and not env.get('evidence'):
            raise ValueError(f"{question['id']}: verified requires evidence")
    gateway_catalog = Path(gateway_config) if gateway_config is not None else root / result['gateway_catalog']
    gateway_schema = root / result['gateway_schema']
    result['gateway'] = {'status': 'missing'}
    if gateway_catalog.is_file() and gateway_schema.is_file():
        settings = json.loads(gateway_catalog.read_text(encoding='utf-8'))
        unique_ids(settings['datasets'], 'gateway datasets')
        datasets = {d['id']: d for d in settings['datasets']}
        semantics = set(datasets) | {d['template_ref'] for d in datasets.values() if d.get('template_ref')}
        tools = {t['name'] for t in json.loads(gateway_schema.read_text(encoding='utf-8'))}
        for question in questions:
            for field, known in [('gateway_data_refs', semantics), ('gateway_tools', tools)]:
                refs = question.get(field)
                if not isinstance(refs, list) or not refs or set(refs) - set(known):
                    raise ValueError(f"{question['id']}: invalid {field}")
            question['gateway_sources'] = {ref: datasets[ref]['backend'] if ref in datasets else 'semantic_template' for ref in question['gateway_data_refs']}
        required = sorted({ref for q in questions for ref in q['gateway_data_refs']})
        inputs = {}
        # This checks only registration, never window/object coverage or business correctness.
        rank = ['configured_not_verified', 'metadata_unconfirmed', 'source_disabled', 'recorded_sample_only', 'synthetic_only', 'not_connected']
        for ref in required:
            candidates = [{'data_ref': d['id'], 'object_name': d.get('object_name'), 'state': mapping_status(d, settings),
                           'metadata_source': d.get('metadata_source')} for d in datasets.values()
                          if d['id'] == ref or d.get('template_ref') == ref]
            state = min((d['state'] for d in candidates), key=rank.index) if candidates else 'not_connected'
            inputs[ref] = {'state': state, 'candidates': candidates}
        result['gateway'] = {'status': 'checked', 'catalog_path': str(gateway_catalog.relative_to(root)) if gateway_catalog.is_relative_to(root) else str(gateway_catalog),
                             'catalog_sha256': digest(gateway_catalog), 'schema_sha256': digest(gateway_schema), 'inputs': inputs}

    for source in result['sources']:
        file = root / source['path']
        source['actual_sha256'] = digest(file) if file.is_file() else None
        source['status'] = ('missing' if source['actual_sha256'] is None else
                            'reviewed' if source['actual_sha256'] == source['reviewed_sha256'] else 'changed')
    for service in services:
        service['observations'] = [observe(path, root) for path in service.get('evidence_files', [])]
    result['counts'] = {key: sum(q['service_coverage'] == key for q in questions) for key in COVERAGE}
    result['environment_counts'] = dict(sorted(Counter(q['environment']['status'] for q in questions).items()))
    result['recommended_ids'] = [q['id'] for q in sorted(questions, key=lambda q: (q['priority'], q['id']))
                                 if q['service_coverage'] == 'candidate']
    result['verified_ids'] = [q['id'] for q in questions if q['environment']['status'] == 'verified']
    result['needs_review'] = any(s['status'] == 'changed' for s in result['sources'])
    return result


def cell(value):
    return str(value).replace('|', '\\|').replace('\n', '<br>')


def render_markdown(result):
    counts = result['counts']
    lines = [
        '# 迎峰度夏业务问句与数据服务覆盖扫描', '',
        '> 自动生成；维护 config/coverage/summer.json 后运行 python3 scripts/scan_coverage.py。', '',
        '**链路：业务问句 → 组合数据逻辑（应用侧）→ 实际数据要求（网关语义）→ 数据侧实际服务。**', '',
        result['environment'], '',
        '## 覆盖摘要', '',
        f"共 {len(result['questions'])} 组：基础数据路径候选 {counts['candidate']}，部分原料路径待补 {counts['partial']}，未找到原料接口 {counts['missing']}。", '',
        '候选表示有接口路径，不表示元数据和业务口径已经核准。应用算法不算数据侧接口缺口；研发网空结果不降低服务能力覆盖。', '',
        '业务范围已验证：' + ('、'.join(result['verified_ids']) or '暂无；同事五点记录只证明特定参数曾返回数据。'), '',
        '## 优先推进', '',
        '先按基础数据路径推进业务实现，单独验证测试数据。元数据和单位未落实时可以用标识清楚的夹具开发，业务结论须用已核准数据。', '',
        '| ID | 业务问句 | 推进优先级 | 研发网情况 |', '|---|---|---|---|']
    by_id = {q['id']: q for q in result['questions']}
    for id in result['recommended_ids']:
        q = by_id[id]
        lines.append('| ' + ' | '.join(map(cell, [id, q['question'], q['priority'], ENVIRONMENT[q['environment']['status']]])) + ' |')
    lines += ['', '## 四层覆盖矩阵', '',
              '| ID／来源 | 业务问句 | 组合数据逻辑（应用侧） | 实际数据要求（网关语义） | 数据侧实际服务 | 覆盖判断和待补数据 |',
              '|---|---|---|---|---|---|']
    methods = {s['id']: s['methods'] for s in result['services']}
    for q in result['questions']:
        service_text = '; '.join(f'{id}: {methods[id]}' for id in q['services']) or '当前资料未找到'
        row = [f"{q['id']}／{q['source']} {q['location']}", q['question'], q['application_derivation'], q['required_data'],
               service_text, COVERAGE[q['service_coverage']] + '：' + q['assessment']]
        lines.append('| ' + ' | '.join(map(cell, row)) + ' |')
    lines += ['', '## MCP 实现映射', '',
              '数据引用为待映射的语义目录项，可按实际对象复制登记；工具已实现不代表数据已接入。', '',
              '目录与工具校验：' + result['gateway']['status'] + '。默认配置保持未接入，避免把未知编码解释为业务指标。', '',
              '| ID | MCP 工具 | 语义数据引用 | 数据源配置 |', '|---|---|---|---|']
    for q in result['questions']:
        lines.append('| ' + ' | '.join(map(cell, [q['id'], '、'.join(q['gateway_tools']),
                     '、'.join(q['gateway_data_refs']),
                     '、'.join(f'{ref}: {backend}' for ref, backend in q.get('gateway_sources', {}).items()) or '配置未读取'])) + ' |')
    lines += ['', '## 具体对象与元数据映射', '',
              '这里只检查登记状态，不访问远端，不证明对象范围、单位口径及历史窗口满足问句。合成数据和离线样本单独标识。', '',
              '扫描配置：' + result['gateway'].get('catalog_path', '未读取') + '。业务验证状态仍以独立证据维护。', '',
              '| 语义要求 | 映射状态 | 已登记引用及对象 |', '|---|---|---|']
    for ref, entry in result['gateway'].get('inputs', {}).items():
        details = '、'.join(f"{item['data_ref']}（{item['object_name']}；{MAPPING[item['state']]}）" for item in entry['candidates'])
        lines.append('| ' + ' | '.join(map(cell, [ref, MAPPING[entry['state']], details or '无'])) + ' |')
    lines += ['', '## 研发网可得性（独立于服务覆盖）', '', '| ID | 状态 | 证据 | 说明 |', '|---|---|---|---|']
    for q in result['questions']:
        env = q['environment']
        lines.append('| ' + ' | '.join(map(cell, [q['id'], ENVIRONMENT[env['status']], '; '.join(env['evidence']) or '无', env['note']])) + ' |')
    lines += ['', '## 资料指纹及复核状态', '', '| 来源 | 文件 | 状态 | 当前 SHA256 |', '|---|---|---|---|']
    for source in result['sources']:
        lines.append('| ' + ' | '.join(map(cell, [source['id'], source['path'], source['status'], source['actual_sha256'] or '本机缺少'])) + ' |')
    lines += ['', '资料指纹变化只提示人工复核语义映射。缺少本地忽略资料时保留既有评估，不声称已复核新资料。', '',
              '## 已保存联调观察', '',
              '这里只读取本地历史记录，不联网，不自动提升任何业务问句的验证状态。', '',
              '| 服务 | 文件 | 记录时间 | 结果 | 有效点数 |', '|---|---|---|---|---|']
    for service in result['services']:
        for item in service['observations']:
            lines.append('| ' + ' | '.join(map(cell, [service['id'], item['path'], item.get('checked_at') or '无',
                                                      item['status'], item.get('valid_points') if item.get('valid_points') is not None else '未知'])) + ' |')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, default=ROOT / 'config/coverage/summer.json')
    parser.add_argument('--gateway-config', type=Path, help='Inspect a deployment catalog instead of the default semantic template')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'docs/coverage')
    parser.add_argument('--check', action='store_true', help='read-only: fail if output is stale or source review is needed')
    args = parser.parse_args(argv)
    try:
        catalog = json.loads(args.catalog.read_text(encoding='utf-8'))
        result = evaluate(catalog, ROOT, args.gateway_config)
        outputs = {'迎峰度夏覆盖扫描.md': render_markdown(result),
                   'summer.json': json.dumps(result, ensure_ascii=False, indent=2) + '\n'}
        if args.check:
            stale = [name for name, text in outputs.items()
                     if not (args.output_dir / name).is_file() or (args.output_dir / name).read_text(encoding='utf-8') != text]
            if stale or result['needs_review']:
                print('CHECK FAILED: ' + ', '.join(stale) + ('; source mapping needs review' if result['needs_review'] else ''), file=sys.stderr)
                return 1
        else:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            for name, text in outputs.items():
                (args.output_dir / name).write_text(text, encoding='utf-8')
            if result['needs_review']:
                print('WARNING: source changed; review the four-layer mapping.', file=sys.stderr)
        print(f"{'CHECK OK' if args.check else 'GENERATED'}: {len(result['questions'])} questions; {result['counts']}")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Coverage scan failed: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
