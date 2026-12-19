"""Private offline regression for the two December 1 grid penetration cases."""
import argparse
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import hashlib
import json
from pathlib import Path

from epri_national_dispatch_bus.series_alignment import (
    analyze_aligned_series, validate_alignment_request,
)

PACK = Path(__file__).resolve().parents[1] / 'runtime/atlas-replay/2026-12-01.json'
START = datetime.fromisoformat('2026-12-01T00:00:00+08:00')
METRICS = {'wind': '16012001', 'pv': '51112001', 'received': '51032001'}
GRIDS = ('安徽电网', '河北电网')


def load_pack(path=PACK):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('回放数据校验失败')
    cases = json.loads(raw)
    if set(cases) != set(GRIDS):
        raise ValueError('电网范围不符')
    return cases


def replay(grid, case):
    series = case['series']
    if set(series) != set(METRICS):
        raise ValueError('指标集合不符')
    loaded = []
    for alias, metric in METRICS.items():
        rows = series[alias]
        expected = 0 if grid == '河北电网' and alias == 'wind' else 1440
        if len(rows) != expected:
            raise ValueError(f'{grid} {alias} 点数不符')
        for i, row in enumerate(rows):
            if (datetime.fromisoformat(row['time']) != START + timedelta(minutes=i)
                    or row['quality'] != 'valid' or not Decimal(str(row['value'])).is_finite()):
                raise ValueError(f'{grid} {alias} 第 {i + 1} 点时间或值异常')
        loaded.append(dict(alias=alias, job_id=alias, object_id=grid, metric_id=metric,
                           method='PwrgridConMeasure', data_source_id='offline',
                           sample_minutes=1, rows=rows, data_coverage='unknown'))
    spec = validate_alignment_request(
        [dict(alias=a, job_id=a) for a in METRICS],
        [dict(name='pct', op='ratio', numerator=['wind', 'pv'], denominator='received', scale=100)])
    result = analyze_aligned_series(loaded, spec['expressions'])['results'][0]
    if result != case['reference']:
        raise ValueError('与三区分析结果不一致')
    answer = dict(grid=grid, date='2026-12-01', timezone='Asia/Shanghai', offline=True,
                  counts={a: len(rows) for a, rows in series.items()},
                  aligned=result['aligned_valid_count'], unit='unknown', business_quality='unknown',
                  skipped_zero=result['zero_or_small_denominator_count'])
    if not series['wind']:
        if answer['aligned'] or result['max'] is not None:
            raise ValueError('缺测时不应输出峰值')
        return dict(answer, status='缺少调度口径风电有功功率，无法计算渗透率')

    # Independent arithmetic check on the validated minute axis, including ties.
    with localcontext() as ctx:
        ctx.prec = 50
        points = []
        for i, rows in enumerate(zip(*(series[a] for a in METRICS), strict=True)):
            wind, pv, received = (Decimal(str(r['value'])) for r in rows)
            if received:
                points.append(((wind + pv) / received * 100, i, wind + pv, received))
        if not points:
            raise ValueError('全天分母均为零')
        peak, index, total, received = max(points, key=lambda p: p[0])
        times = [(START + timedelta(minutes=p[1])).isoformat() for p in points if p[0] == peak]
        if (len(points) != answer['aligned'] or peak != Decimal(result['max'])
                or times[0] != result['max_time']
                or any(Decimal(result['max_components'][a]) != Decimal(str(series[a][index]['value']))
                       for a in METRICS)):
            raise ValueError('独立复算与网关不一致')
    return dict(answer, peak_percent=str(peak), peak_times=times, renewable=str(total),
                received=str(received), components=result['max_components'])


def replay_grid(grid: str, date: str) -> dict:
    """离线计算安徽电网或河北电网 2026-12-01 新能源出力渗透率峰值及同期分项。
    按北京时间逐分钟计算（调度口径风电有功功率+含低压分布式光伏发电电力）
    /电网含低压分布式发受电电力×100。缺测不补零，单位和业务质量未知。
    """
    if grid not in GRIDS or date != '2026-12-01':
        raise ValueError('回放仅包含安徽电网和河北电网 2026-12-01')
    return replay(grid, load_pack()[grid])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stdio', action='store_true')
    parser.add_argument('--check', action='store_true', help='只输出点数')
    args = parser.parse_args()
    if args.stdio:
        from mcp.server.fastmcp import FastMCP
        server = FastMCP('private-grid-replay')
        server.tool()(replay_grid)
        server.run(transport='stdio')
    else:
        for grid in GRIDS:
            answer = replay_grid(grid, '2026-12-01')
            print(json.dumps({k: answer[k] for k in ('grid', 'counts', 'aligned')}
                             if args.check else answer, ensure_ascii=False))
