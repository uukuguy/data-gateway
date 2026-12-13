"""Evidence references and generic documents chosen by the model, without topic templates."""
from html import escape
import json
import math
from pathlib import Path
import re
from typing import Literal

from pydantic import Field
from .contracts import StrictModel


class Reference(StrictModel):
    evidence_id: str
    pointer: str = ''


class Metric(StrictModel):
    id: str = Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')
    label: str
    ref: Reference
    unit: str = ''
    decimals: int = Field(default=2, ge=0, le=6)


class Section(StrictModel):
    heading: str
    body: str


class ChartSeries(StrictModel):
    label: str
    pointer: str


class Chart(StrictModel):
    title: str
    kind: Literal['line', 'bar']
    data: Reference
    x_pointer: str
    series: list[ChartSeries] = Field(min_length=1, max_length=4)
    unit: str = ''


class Document(StrictModel):
    title: str
    summary: str
    sections: list[Section] = Field(min_length=1)
    metrics: list[Metric] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)
    citations: list[str] = Field(min_length=1)


def pointer(value, path):
    if not path:
        return value
    if not path.startswith('/'):
        raise ValueError('Use a JSON pointer beginning with /')
    for part in path[1:].split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


SOURCE_KEYS = ('data_environment', 'source_instance', 'service_instance')
SAMPLE_ORIGINS = {'synthetic', 'recorded_sample'}
ENVIRONMENTS = SAMPLE_ORIGINS | {'historical_copy', 'historical', 'live_production', 'unknown'}


def evidence_origins(value, *, include_legacy=True):
    """Read service provenance, including nested packets, without treating row fields as environments."""
    if isinstance(value, dict):
        provenance = value.get('provenance')
        if isinstance(provenance, dict) and 'data_environment' in provenance:
            label = provenance['data_environment']
            yield label if isinstance(label, str) and label in ENVIRONMENTS else 'unknown'
        origin = value.get('origin')
        if include_legacy and isinstance(origin, str) and origin in ('source', 'synthetic', 'recorded_sample'):
            yield origin
        for child in value.values():
            yield from evidence_origins(child, include_legacy=include_legacy)
    elif isinstance(value, list):
        for child in value:
            yield from evidence_origins(child, include_legacy=include_legacy)


class EvidenceStore:
    def __init__(self, allow_synthetic=False):
        self.items = {}
        self.discovery_tools = set()
        self.allow_synthetic = allow_synthetic

    def add(self, tool, arguments, result):
        identifier = f'e{len(self.items)+1:04d}'
        # The legacy discovery catalog lists origins of available references.
        # A service packet's own environment still applies to the entire response.
        if not self.allow_synthetic and any(
            tag in SAMPLE_ORIGINS for tag in evidence_origins(result, include_legacy=tool != 'find_operation_data')
        ):
            result = {'status': 'unavailable', 'gaps': [
                'Task forbids synthetic/sample data. Report the gap without using these values.'
            ]}
        self.items[identifier] = {'tool': tool, 'arguments': arguments, 'result': result}
        data = result.get('data') if isinstance(result, dict) else None
        if (isinstance(data, dict) and data.get('query_executed') is True
                and (data.get('truncated') is True or data.get('whole_result_returned') is False)):
            self.items[identifier]['query_truncated'] = True
        return identifier

    def resolve(self, ref, require_complete=False):
        ref = Reference.model_validate(ref)
        item = self.items[ref.evidence_id]
        root = item['result']
        value = root
        parent = root if isinstance(root, dict) else {}
        lineage = []
        if isinstance(value, dict):
            lineage.append(value)
        if ref.pointer:
            if not ref.pointer.startswith('/'):
                raise ValueError('Expected JSON pointer')
            for part in ref.pointer[1:].split('/'):
                part = part.replace('~1', '/').replace('~0', '~')
                value = value[int(part)] if isinstance(value, list) else value[part]
                if isinstance(value, dict):
                    lineage.append(value)
        for candidate in lineage:
            if candidate.get('status') in {'ok', 'partial', 'unavailable', 'error'}:
                parent = candidate
        if item.get('query_truncated'):
            parent = {**root, 'status': 'partial'}
            if require_complete:
                raise ValueError('Query was truncated. Narrow the request or aggregate at source. Partial calculations require allow_partial=true.')
        if require_complete and parent.get('status') != 'ok':
            raise ValueError('Complete input required; selected result is not ok')
        origins = [p.get('provenance', {}).get('origin') for p in lineage if isinstance(p.get('provenance'), dict)]
        if not self.allow_synthetic and item['tool'] != 'find_operation_data' and any(o in {'synthetic', 'recorded_sample'} for o in origins):
            raise ValueError('Task does not allow synthetic/sample data')
        # Nested result status can be more specific than the enclosing service provenance.
        context = {}
        for node in lineage:
            provenance = node.get('provenance')
            if isinstance(provenance, dict):
                context.update({key: provenance[key] for key in SOURCE_KEYS if key in provenance})
        if context:
            parent = {**parent, 'provenance': {**(parent.get('provenance') or {}), **context}}
        return value, parent

    def number(self, ref, require_complete=True):
        value, parent = self.resolve(ref, require_complete)
        if type(value) not in {int, float} or not math.isfinite(value):
            raise ValueError('Reference must resolve to a finite number')
        return value, parent

    def calculate(self, args):
        operation = args['operation']
        pairs = [self.number(ref, not args.get('allow_partial', False)) for ref in args['inputs']]
        values = [p[0] for p in pairs]
        if not values:
            raise ValueError('At least one input reference is required')
        if operation in {'difference', 'ratio', 'percent_change'} and len(values) != 2:
            raise ValueError('This operation requires two inputs in current, baseline order')
        traces = [p[1].get('provenance') or {} for p in pairs]
        contexts = [{key: trace[key] for key in SOURCE_KEYS if key in trace} for trace in traces]
        mixed = any(p[1].get('mixed_sources') is True for p in pairs) or any(c != contexts[0] for c in contexts)
        if operation == 'percent_change':
            if mixed or any(traces[0].get(k) != traces[1].get(k) for k in (
                'data_ref', 'object_name', 'indicator', 'unit', 'origin',
            )):
                raise ValueError('Percent change requires matching object, indicator, unit, origin and source environment')
        operations = {'sum': lambda: math.fsum(values), 'mean': lambda: math.fsum(values)/len(values),
                      'min': lambda: min(values), 'max': lambda: max(values),
                      'difference': lambda: values[0]-values[1], 'ratio': lambda: values[0]/values[1],
                      'percent_change': lambda: (values[0]/values[1]-1)*100,
                      'scale': lambda: values[0]*args.get('factor', 1)}
        if operation not in operations:
            raise ValueError('Unknown calculation operation')
        if operation == 'scale' and len(values) != 1:
            raise ValueError('scale requires one input')
        value = operations[operation]()
        if not math.isfinite(value):
            raise ValueError('Calculation is not finite')
        source = {'mixed_sources': True} if mixed else {'provenance': contexts[0]} if contexts[0] else {}
        return {**source, 'status': 'partial' if any(p[1].get('status') == 'partial' for p in pairs) else 'ok',
                'value': value, 'operation': operation, 'inputs': args['inputs'], 'factor': args.get('factor'),
                'unit': '%' if operation == 'percent_change' else args.get('unit', ''),
                'note': 'Computed locally from referenced MCP values; no topic-specific calculation.'}


def chart_values(chart, store):
    points, parent = store.resolve(chart.data)
    if not isinstance(points, list) or not 1 <= len(points) <= 500:
        raise ValueError('Charts need 1..500 actual rows; request gateway grouping for larger data')
    xs = [str(pointer(p, chart.x_pointer)) for p in points]
    series = []
    for item in chart.series:
        values = [pointer(p, item.pointer) for p in points]
        if any(v is not None and (type(v) not in {int, float} or not math.isfinite(v)) for v in values):
            raise ValueError('Chart fields must be numeric or null')
        series.append((item.label, values))
    return xs, series, parent


def svg_chart(chart, store):
    xs, series, parent = chart_values(chart, store)
    all_values = [v for _, values in series for v in values if v is not None]
    if not all_values:
        raise ValueError('No numeric chart values')
    width, height, left, top, plotw, ploth = 640, 285, 66, 28, 546, 204
    lo = min(0, min(all_values)) if chart.kind == 'bar' else min(all_values)
    hi = max(all_values)
    span = hi-lo or 1
    lo -= span*.06 if chart.kind == 'line' else 0
    hi += span*.1
    y = lambda v: top+ploth-(v-lo)/(hi-lo)*ploth
    x = lambda i: left+(i+.5)*plotw/len(xs)
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(chart.title)}"><title>{escape(chart.title)}</title>']
    for i in range(5):
        value = lo+(hi-lo)*i/4
        parts.append(f'<path d="M{left},{y(value):.2f}H{left+plotw}" stroke="#e2e8f0"/><text x="{left-8}" y="{y(value)+4:.2f}" text-anchor="end">{value:,.0f}</text>')
    colors = ['#2459bd', '#b57614', '#57738e', '#0f766e']
    for k, (name, values) in enumerate(series):
        if chart.kind == 'line':
            commands, connected = [], False
            for i, value in enumerate(values):
                if value is None:
                    connected = False
                    continue
                commands.append(f"{'L' if connected else 'M'}{x(i):.2f},{y(value):.2f}")
                connected = True
            dash = ' stroke-dasharray="6 4"' if k % 2 else ''
            parts.append(f'<path d="{" ".join(commands)}" fill="none" stroke="{colors[k]}" stroke-width="2.5"{dash}/>')
        else:
            bw = min(42, plotw/len(xs)*.7/len(series))
            for i, value in enumerate(values):
                if value is None:
                    continue
                xx = x(i)+(k-len(series)/2)*bw
                parts.append(f'<rect x="{xx:.2f}" y="{min(y(value),y(0)):.2f}" width="{max(1,bw-2):.2f}" height="{abs(y(value)-y(0)):.2f}" rx="2" fill="{colors[k]}"><title>{escape(xs[i])} {escape(name)}: {value:,.2f} {escape(chart.unit)}</title></rect>')
    for i in sorted({0, len(xs)//3, len(xs)*2//3, len(xs)-1}):
        label = xs[i][5:10] if re.match(r'\d{4}-\d{2}-\d{2}', xs[i]) else xs[i][:14]
        parts.append(f'<text x="{x(i):.2f}" y="{top+ploth+25}" text-anchor="middle">{escape(label)}</text>')
    parts.append(f'<text x="{left}" y="16">{escape(chart.unit)}</text></svg>')
    legend = '<div class="legend">'+''.join(f'<span style="--c:{colors[i]}">{escape(name)}</span>' for i,(name,_) in enumerate(series))+'</div>'
    table = '<details><summary>查看图表数据</summary><div class="table-wrap"><table><thead><tr><th>范围</th>'+''.join('<th>'+escape(n)+'</th>' for n,_ in series)+'</tr></thead><tbody>'
    for i, label in enumerate(xs):
        table += '<tr><td>'+escape(label)+'</td>'+''.join('<td>'+('缺测' if v[i] is None else f'{v[i]:,.2f}')+'</td>' for _,v in series)+'</tr>'
    table += '</tbody></table></div></details>'
    notice = '<p>图表仅展示部分数据。</p>' if parent.get('status') == 'partial' else ''
    return notice+legend+''.join(parts)+table


def source_summary(items, used):
    """Only task-managed links count. Grouping self-declarations never proves independence."""
    groups = {}
    for key in sorted(used):
        item = items[key]
        group = item.get('source_group')
        if group is None:
            continue
        row = groups.setdefault(group, {'descriptions': [], 'calls': []})
        description = item.get('source_description_id')
        if description is None:
            row['descriptions'].append(key)
        else:
            if (description not in used or items[description].get('source_group') != group
                    or 'source_description_id' in items[description]):
                raise ValueError('Evidence does not match its source description')
            declared = items[description]['result']['provenance']
            actual = item['result']['provenance']
            if any(declared.get(field) != actual.get(field) for field in SOURCE_KEYS):
                raise ValueError('Evidence identity differs from the reviewed service')
            row['calls'].append(key)
    lines = []
    shared = False
    for group, row in sorted(groups.items()):
        services = {items[key]['result']['provenance']['service_instance'] for key in row['descriptions']}
        row['service_count'] = len(services)
        shared |= len(services) > 1
        lines.append(f"来源组 {group} · {len(services)} 个服务实例")
        for description in row['descriptions']:
            calls = [key for key in row['calls'] if items[key]['source_description_id'] == description]
            lines.append(f'自述 {description}' + (' · 调用 ' + '、'.join(calls) if calls else ''))
    if lines:
        lines.append('分组依据为服务声明，未验证来源之间的独立性。')
    return groups, lines, shared


def render_document(document, store, requirements, output):
    doc = Document.model_validate(document)
    ids = [m.id for m in doc.metrics]
    if len(ids) != len(set(ids)):
        raise ValueError('Metric ids must be unique')
    headings = '\n'.join(s.heading for s in doc.sections)
    missing = [name for name in requirements.delivery.required_sections if name not in headings]
    if missing:
        raise ValueError('Required section headings missing: '+', '.join(missing))
    if doc.charts and not requirements.presentation.charts:
        raise ValueError('Task requests no charts')
    metrics = {}
    for metric in doc.metrics:
        value, parent = store.number(metric.ref, require_complete=False)
        metrics[metric.id] = f'{value:,.{metric.decimals}f}' + (' '+metric.unit if metric.unit else '')
        if parent.get('status') == 'partial':
            metrics[metric.id] += '（部分数据）'
    def text(value):
        def expand(match):
            if match[1] not in metrics:
                raise ValueError('Unknown metric placeholder '+match[1])
            return metrics[match[1]]
        return re.sub(r'\{\{([a-z][a-z0-9_]*)\}\}', expand, value)
    total = len(text(doc.summary))+sum(len(text(s.body)) for s in doc.sections)
    bound = {'concise': 1400, 'standard': 6500, 'detailed': 16000}[requirements.delivery.length]
    if requirements.delivery.max_chars is not None:
        bound = min(bound, requirements.delivery.max_chars)
    if total > bound:
        raise ValueError(f'Text exceeds {requirements.delivery.length} length budget {bound}')
    used = set(doc.citations) | {m.ref.evidence_id for m in doc.metrics} | {c.data.evidence_id for c in doc.charts}
    pending = list(used)
    while pending:
        identifier = pending.pop()
        if identifier not in store.items:
            raise ValueError('Report cites an unknown evidence id')
        item = store.items[identifier]
        dependencies = [item.get('preflight_evidence_id'), item.get('source_description_id')]
        if item['tool'] == 'calculate':
            dependencies.extend(source['evidence_id'] for source in item['arguments']['inputs'])
        for dependency in dependencies:
            if dependency is not None and dependency not in used:
                used.add(dependency)
                pending.append(dependency)
    if not used <= store.items.keys():
        raise ValueError('Report cites an unknown evidence id')
    if not any(item['tool'] in store.discovery_tools or item['tool'] in {'find_operation_data', 'list_source_tables', 'query_source_metadata', 'discover_measurement_services', 'discover_data_capabilities', 'discover_business_services', 'search_data_catalog', 'describe_data_table', 'list_object_metrics', 'discover_metric_sources'}
               for item in store.items.values()):
        raise ValueError('Discover data through MCP before submitting a report')
    groups, source_lines, shared = source_summary(store.items, used)
    references = [', '.join(sorted(used)), *source_lines]
    origins = set()
    gaps = []
    def collect(value):
        if isinstance(value, dict):
            if isinstance(value.get('gaps'), list):
                gaps.extend(value['gaps'])
            for v in value.values():
                collect(v)
        elif isinstance(value, list):
            for v in value:
                collect(v)
    truncated = []
    for identifier in sorted(used):
        result = store.items[identifier]['result']
        if store.items[identifier].get('query_truncated'):
            truncated.append(identifier)
            gaps.append(f'{identifier} 查询已截断，仅返回部分记录，不能据此推断全量。')
        origins.update(evidence_origins(result))
        collect(result)
    synthetic = bool(origins.intersection({'synthetic', 'recorded_sample'}))
    if synthetic and not requirements.data.allow_synthetic and (doc.metrics or doc.charts):
        raise ValueError('Task does not permit synthetic/sample data in metrics or charts')
    sections = [(s.heading, text(s.body)) for s in doc.sections]
    rendered_charts = [(c.title, svg_chart(c, store)) for c in doc.charts]
    if gaps and not any('局限' in h or '缺口' in h or '依据' in h for h,_ in sections):
        raise ValueError('Observed gaps require a limitations section')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output/'document.json').write_text(doc.model_dump_json(indent=2), encoding='utf-8')
    badge = '合成/样本数据演练；不能作为真实业务事实' if synthetic else '基于MCP实际返回；缺口以来源为准'
    if shared:
        badge += ' · 多个服务声明同一来源，不能作为独立佐证'
    if truncated:
        badge += ' · 查询已截断，仅展示部分记录（' + '、'.join(truncated) + '）'
    if 'historical_copy' in origins:
        badge += ' · 引用了历史副本，不能据此判断当前生产状态'
    if 'historical' in origins:
        badge += ' · 引用了历史数据，需核对有效时段'
    if 'unknown' in origins:
        badge += ' · 部分来源的数据环境未确认'
    if requirements.delivery.format == 'markdown':
        lines = ['# '+doc.title, '', '> '+badge, '', text(doc.summary), '']
        for h, body in sections:
            lines += ['## '+h, '', body, '']
        for title, graphic in rendered_charts:
            lines += ['## '+title, '', graphic, '']
        lines += ['## 来源记录', '', '\n\n'.join(references), '']
        filename, rendered = 'report.md', '\n'.join(lines)
    else:
        css = (Path(__file__).parent/'assets/report.css').read_text(encoding='utf-8')
        if requirements.presentation.theme == 'compact':
            css += 'header{padding:22px}main{max-width:1000px}.panel{padding:18px;margin-top:14px}h1{font-size:30px}'
        cards = ''.join('<div class="card"><div class="label">'+escape(m.label)+'</div><div class="number">'+escape(metrics[m.id])+'</div></div>' for m in doc.metrics)
        body = ''.join('<section class="panel"><h2>'+escape(h)+'</h2><p style="white-space:pre-wrap">'+escape(t)+'</p></section>' for h,t in sections)
        charts = ''.join('<section class="panel"><h2>'+escape(title)+'</h2>'+graphic+'</section>' for title,graphic in rendered_charts)
        evidence = json.dumps({key:store.items[key] for key in sorted(used)}, ensure_ascii=False).replace('<','\\u003c')
        gap_html = '<details><summary>查看实际数据缺口</summary><pre>'+escape(json.dumps(gaps,ensure_ascii=False,indent=2))+'</pre></details>' if gaps else ''
        filename = 'report.html'
        rendered = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escape(doc.title)+'</title><style>'+css+'header:after{content:none}.number{font-size:27px}.chart-note{overflow-wrap:anywhere}.cards{grid-template-columns:repeat(auto-fit,minmax(180px,1fr))}@media(max-width:600px){svg text{font-size:17px}.panel{overflow:hidden}}</style></head><body><main><header><span class="badge">自主模型运行 · '+escape(badge)+'</span><h1>'+escape(doc.title)+'</h1></header><div class="notice">'+escape(badge)+'</div><section class="summary" style="margin-top:22px">'+escape(text(doc.summary))+'</section><div class="cards">'+cards+'</div>'+body+charts+gap_html+'<details><summary>来源与调用引用</summary><pre>'+escape('\n'.join(references))+'</pre></details><footer class="foot">内容、数据请求及图表选择由模型生成；客户端执行标准MCP、引用计算与渲染。正式capstone及真实业务验收另行完成。</footer><script type="application/json" id="evidence">'+evidence+'</script></main></body></html>')
    (output/filename).write_text(rendered, encoding='utf-8')
    return {'file': filename, 'checks': {'required_sections': True, 'references_valid': True, 'length': True,
                                       'format': requirements.delivery.format, 'charts': len(doc.charts)},
            'source_groups': [{'group': group, **row} for group, row in sorted(groups.items())],
            'independent_source_verified': False,
            'origins': sorted(origins), 'has_gaps': bool(gaps), 'citations': sorted(used)}
