#!/usr/bin/env python3
"""Render one offline HTML answer using only captured MCP outputs and checked facts."""
import argparse
from datetime import datetime
from html import escape
import json
import math
from pathlib import Path


COLORS = ['#2459bd', '#7286a3', '#b57614']


def line_chart(points, prior, compact=False):
    width, height, left, top, plotw, ploth = 1060, 330, 64, 26, 964, 252
    if compact:
        width, height, left, top, plotw, ploth = 380, 280, 56, 26, 304, 200
    low = math.floor(min(p['statistics']['min']['value'] for p in points) / 1000) * 1000
    high = math.ceil(max(p['statistics']['max']['value'] for p in points) / 1000) * 1000
    x = lambda i: left + i * plotw / (len(points) - 1)
    y = lambda v: top + ploth - (v - low) / (high - low) * ploth
    svg = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="92天每日负荷范围与同期最大负荷"><title>合成范围每日负荷，单位MW</title>']
    for value in range(low, high + 1, 1000):
        yy = y(value)
        svg += [f'<path d="M{left},{yy}H{left+plotw}" class="grid"/>', f'<text x="{left-12}" y="{yy+4}" text-anchor="end">{value:,}</text>']
    path = ' '.join(f'{x(i):.2f},{y(p["statistics"]["max"]["value"]):.2f}' for i,p in enumerate(points))
    lower = ' '.join(f'{x(i):.2f},{y(points[i]["statistics"]["min"]["value"]):.2f}' for i in reversed(range(len(points))))
    svg.append(f'<polygon points="{path} {lower}" fill="#2459bd" fill-opacity=".08"/>')
    for color, key, source, dashed in [(COLORS[0], 'max', points, False), (COLORS[2], 'mean', points, False), (COLORS[1], 'max', prior, True)]:
        values = [p['statistics'][key] for p in source]
        coords = ' '.join(f'{x(i):.2f},{y(v["value"] if isinstance(v,dict) else v):.2f}' for i,v in enumerate(values))
        dash = ' stroke-dasharray="5 5"' if dashed else ''
        svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.5"{dash}/>')
    for i, point in enumerate(points):
        date = point['window_start'][:10]
        stats = point['statistics']
        if date.endswith('-01') or i == len(points)-1:
            svg.append(f'<text x="{x(i):.2f}" y="{top+ploth+28}" text-anchor="middle">{date[5:]}</text>')
        tip = f"{date}　最大 {stats['max']['value']:,} MW　最小 {stats['min']['value']:,} MW　均值 {stats['mean']:,.2f} MW　上年同日最大 {prior[i]['statistics']['max']['value']:,} MW"
        svg.append(f'<rect x="{x(i)-plotw/len(points)/2:.2f}" y="{top}" width="{plotw/len(points):.2f}" height="{ploth}" fill="transparent"><title>{escape(tip)}</title></rect>')
    svg += [f'<line class="day-marker" data-left="{left}" data-plotw="{plotw}" x1="{left}" x2="{left}" y1="{top}" y2="{top+ploth}" stroke="#405776" stroke-width="1" stroke-dasharray="3 4"/>', '<text x="64" y="15">MW</text>', '</svg>']
    return ''.join(svg)


def bar_chart(labels, values, legends, colors, unit, grouped=True):
    width, height, left, top, plotw, ploth = 510, 300, 60, 30, 425, 214
    largest = max(max(series) for series in values)
    rough = largest / 4
    scale = 10 ** math.floor(math.log10(rough))
    tick = next(v * scale for v in (1, 2, 2.5, 4, 5, 10) if v * scale >= rough)
    maximum = math.ceil(largest / tick) * tick
    y = lambda v: top + ploth - v / maximum * ploth
    svg = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(unit)}对比柱图"><title>{escape(unit)}对比</title>']
    for i in range(int(maximum / tick) + 1):
        value = tick * i
        svg.append(f'<path d="M{left},{y(value):.2f}H{left+plotw}" class="grid"/><text x="{left-10}" y="{y(value)+4:.2f}" text-anchor="end">{value:,.0f}</text>')
    group_width = plotw / len(labels)
    bar_width = min(48, group_width * .62 / len(values))
    for i, label in enumerate(labels):
        center = left + group_width * (i + .5)
        for j, series in enumerate(values):
            value = series[i]
            xx = center - len(values) * bar_width / 2 + j * bar_width
            color = colors[j] if grouped else colors[i]
            svg.append(f'<rect x="{xx:.2f}" y="{y(value):.2f}" width="{bar_width-3:.2f}" height="{top+ploth-y(value):.2f}" rx="3" fill="{color}"><title>{escape(label)} {escape(legends[j])}：{value:,.3f} {escape(unit)}</title></rect>')
            svg.append(f'<text x="{xx+(bar_width-3)/2:.2f}" y="{y(value)-8:.2f}" text-anchor="middle" class="bar-label">{value:,.1f}</text>')
        svg.append(f'<text x="{center:.2f}" y="{top+ploth+26}" text-anchor="middle">{escape(label)}</text>')
    svg += [f'<text x="{left}" y="16">{escape(unit)}</text>', '</svg>']
    return ''.join(svg)


def render(root):
    read = lambda name: json.loads((root / name).read_text(encoding='utf-8'))
    facts = read('facts.json')
    if facts['status'] != 'passed':
        raise ValueError('Application checks must pass before rendering the answer')
    rows = read('analysis-results.json')['structuredContent']['data']
    charts = read('chart-results.json')['structuredContent']['data']
    if any(r['result']['status'] != 'ok' for r in charts):
        raise ValueError('Chart inputs must be complete')
    daily = rows[0]['result']['data']['points']
    prior_daily = charts[2]['result']['data']['points']
    if len(daily) != len(prior_daily) or any(p['window_start'][5:] != q['window_start'][5:] for p,q in zip(daily, prior_daily)):
        raise ValueError('Daily comparison dates are not aligned')
    m = facts['metrics']
    monthly = [[p['statistics']['sum'] / 100000 for p in row['result']['data']['points']] for row in charts[:2]]
    for data, expected in zip(monthly, [m['energy_MWh'], m['prior_energy_MWh']]):
        if not math.isclose(sum(data) * 100000, expected):
            raise ValueError('Monthly and period energy disagree')
    ids = [r['result']['provenance']['request_id'] for r in rows + charts]
    embedded = {'scope': '全国合成范围（省甲与省乙），非实际全国电网', 'source_request_ids': ids,
                'facts': facts, 'daily_load': daily, 'prior_daily_load': prior_daily,
                'monthly_energy_MWh': [r['result']['data']['points'] for r in charts[:2]],
                'requests': [r['query'] for r in rows + charts]}
    json_payload = json.dumps(embedded, ensure_ascii=False).replace('<', '\\u003c')
    daily_svg = line_chart(daily, prior_daily)
    daily_mobile_svg = line_chart(daily, prior_daily, compact=True)
    monthly_svg = bar_chart(['6月','7月','8月'], monthly, ['2026','2025'], [COLORS[0],COLORS[1]], '亿kWh')
    peaks = [m['current_peak'], rows[4]['result']['data']['summary']['max']['value'], rows[5]['result']['data']['summary']['max']['value']]
    peak_svg = bar_chart(['总范围','省甲','省乙'], [peaks], ['独立峰值'], [COLORS[0], '#547aa4', '#8495ad'], 'MW', False)
    gap_names = {6:'多年历史基准',7:'2023年同期',8:'缺测对象',9:'未知语义对象',10:'故障对象'}
    daily_table = ''.join(f"<tr><td>{p['window_start'][:10]}</td><td>{p['statistics']['max']['value']:,}</td><td>{p['statistics']['min']['value']:,}</td><td>{p['statistics']['mean']:,.2f}</td><td>{q['statistics']['max']['value']:,}</td></tr>" for p,q in zip(daily,prior_daily))
    gap_rows = []
    for i, name in gap_names.items():
        r = rows[i]['result']; calc = r.get('calculation') or {}
        amount = f"{calc.get('valid_points', 0):,} / {calc.get('expected_points', 0):,} 点" if calc else '未取得数据'
        gap_rows.append(f"<tr><td>{name}</td><td><span class='tag'>{r['status']}</span></td><td>{amount}</td><td>{'；'.join(escape(g['reason']) for g in r['gaps'])}</td></tr>")
    html = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 32 32%27%3E%3Crect width=%2732%27 height=%2732%27 rx=%276%27 fill=%27%231e40af%27/%3E%3Cpath d=%27M7 22L13 12L19 18L25 8%27 fill=%27none%27 stroke=%27white%27 stroke-width=%272%27/%3E%3C/svg%3E"><title>今夏用电情况分析 · MCP离线演练</title>
<style>
:root{--ink:#142b46;--muted:#52647b;--blue:#1e40af;--accent:#2459bd;--amber:#b57614;--line:#e0e7ef;--paper:#fff;--bg:#f4f6f9;--navy:#142d4e;--radius:14px;--fast:180ms}*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:24px;color-scheme:light}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}a{color:var(--blue)}main{max-width:1240px;margin:auto;padding:28px 40px 48px}.skip{position:absolute;left:16px;top:-100px;background:white;padding:12px 18px;z-index:20}.skip:focus{top:10px}.mast{display:flex;justify-content:space-between;align-items:center;gap:16px;font-size:12px;letter-spacing:1px;color:var(--muted);margin-bottom:24px}.brand{display:flex;align-items:center;gap:12px;color:var(--navy);font-weight:750;letter-spacing:1.5px}.brandmark{width:34px;height:34px;flex-shrink:0}.brand small{display:block;font-size:10px;letter-spacing:1.8px;font-weight:500;color:var(--muted)}.actions{display:flex;gap:10px}button{min-height:44px;display:inline-flex;align-items:center;justify-content:center;gap:8px;border:1px solid var(--line);border-radius:8px;background:white;padding:10px 15px;color:var(--ink);cursor:pointer;font:inherit;font-size:13px;transition:background var(--fast),border-color var(--fast),box-shadow var(--fast);touch-action:manipulation}button svg{width:16px;height:16px;margin:0;overflow:visible;flex-shrink:0}button.primary{background:var(--blue);border-color:var(--blue);color:white}button:hover{background:#eaf0fa;border-color:#a2b5d4}button.primary:hover{background:#16358e;color:white}button:active{box-shadow:inset 0 0 0 2px #b9c6df}:focus-visible{outline:3px solid #b57614;outline-offset:4px}header{background:var(--navy);color:white;padding:34px 38px 30px;border-radius:16px;position:relative;overflow:hidden}header:after{content:"2026";position:absolute;right:30px;top:6px;font:750 102px/1.3 ui-monospace,SFMono-Regular,Consolas,monospace;letter-spacing:-9px;color:#ffffff0c;pointer-events:none}h1{font-size:42px;letter-spacing:-1.2px;line-height:1.25;margin:16px 0 12px;font-weight:720}h2{font-size:20px;line-height:1.4;margin:0 0 8px;letter-spacing:-.3px}h3{font-size:17px;margin:0 0 8px}.subtitle{color:#d0dced;margin:0;font-size:15px}.eyebrow{font-size:11px;letter-spacing:2.2px;color:#b5c8e0;margin-bottom:10px}.badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;background:#eaf0fb;color:var(--blue);border-radius:5px;padding:5px 10px;font-weight:650;white-space:nowrap}header .badge{background:#ffffff13;border:1px solid #627b9c;color:#eff4ff;position:relative;z-index:1}header .badge:before{content:"";width:5px;height:5px;border-radius:50%;background:#e8b65d}.meta{display:flex;flex-wrap:wrap;gap:10px 22px;margin-top:22px;padding-top:18px;border-top:1px solid #6d86a14d;color:#d0dced;font-size:12px;position:relative;z-index:1}.notice{border:1px solid #ead9b7;border-left:3px solid #ba862c;background:#fffbf2;padding:14px 18px;margin:20px 0 0;color:#745720;border-radius:8px;font-size:13px;line-height:1.85}.notice strong{font-size:14px;display:block;margin-bottom:2px}.contents{display:flex;align-items:center;gap:8px;border-bottom:1px solid var(--line);margin:20px 0 24px;overflow-x:auto}.contents a{display:inline-flex;align-items:center;gap:7px;min-height:44px;padding:10px 14px;text-decoration:none;white-space:nowrap;font-size:13px;font-weight:550;color:var(--muted);border-bottom:2px solid transparent;transition:color var(--fast),border-color var(--fast)}.contents a:hover{color:var(--blue);border-bottom-color:var(--blue)}.contents a:first-child{padding-left:0;color:var(--blue)}.contents em{font-style:normal;font:11px ui-monospace,monospace;opacity:.65}.summary{font-size:16px;line-height:1.95;margin:0 0 24px;max-width:1000px}.summary strong{color:#15396d}.section-label{font-size:11px;letter-spacing:1.4px;color:var(--muted);font-weight:650;margin:0 0 10px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:22px 0}.card,.panel{background:var(--paper);border:1px solid var(--line);border-radius:var(--radius)}.card{padding:22px 20px;position:relative;overflow:hidden;box-shadow:0 3px 8px #1a355006}.card:first-child{border-top:3px solid var(--blue);padding-top:20px}.label{font-size:13px;color:var(--muted)}.number{font-size:32px;line-height:1.45;letter-spacing:-1.25px;font-weight:720;margin:10px 0 8px;font-variant-numeric:tabular-nums}.number small{font-size:12px;font-weight:500;letter-spacing:0;margin-left:3px;color:var(--muted)}.card .note{font-size:12px;color:var(--muted);line-height:1.6}.positive{color:var(--blue)}.panel{padding:26px 28px;margin-top:22px;box-shadow:0 3px 8px #1a355004;scroll-margin-top:24px}.panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:18px}.panel p{margin:5px 0 0;color:var(--muted);font-size:13px;line-height:1.8}.figure-number{font:11px ui-monospace,monospace;color:var(--blue);letter-spacing:1px;margin-bottom:8px}.legend{display:flex;flex-wrap:wrap;gap:18px;font-size:12px;color:var(--muted);margin:18px 0 4px}.legend span{display:inline-flex;align-items:center;gap:7px}.legend span:before{content:"";display:inline-block;width:17px;height:3px;background:var(--c)}.legend span.dashed:before{height:0;border-top:2px dashed var(--c);background:none}svg{display:block;width:100%;height:auto;overflow:visible;margin-top:12px}svg text{font-size:12px;fill:#52647b;font-variant-numeric:tabular-nums}svg .bar-label{font-size:12px;fill:#324c70;font-weight:600}.grid{stroke:#e7edf4;stroke-width:1}.two{display:grid;grid-template-columns:1fr 1fr;gap:22px}.two .panel{min-width:0}.insights{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:24px}.insight{padding:22px 24px;border:1px solid #dce6f3;border-radius:12px;background:#edf2f9}.insight p{margin:6px 0;font-size:14px;color:#3f5570;line-height:1.85}.insight .label{color:#526b8c;margin-bottom:8px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px;margin-top:15px;white-space:nowrap;font-variant-numeric:tabular-nums}th,td{text-align:left;border-bottom:1px solid #e9eef4;padding:13px 10px}th{font-size:12px;color:var(--muted);font-weight:550;background:#f8fafc}tbody tr:hover{background:#f3f6fb}.tag{background:#eef2f7;color:#3f5570;border-radius:4px;padding:4px 8px;font:12px ui-monospace,monospace}.foot{margin-top:28px;font-size:12px;color:var(--muted);border-top:1px solid var(--line);padding-top:20px;line-height:1.9}details{margin-top:18px;font-size:13px}summary{min-height:44px;display:flex;align-items:center;cursor:pointer;font-weight:600;color:var(--blue);gap:9px}summary:before{content:"+";font:18px ui-monospace,monospace}details[open]>summary:before{content:"−"}pre{padding:16px;background:#f5f7fa;border-radius:8px;overflow:auto;font-size:11px;line-height:1.7;max-height:260px;white-space:pre-wrap;word-break:break-all}.chart-note{font-size:12px;color:var(--muted);margin-top:8px;line-height:1.8}.day-controls{display:grid;grid-template-columns:125px 1fr;align-items:center;gap:6px 18px;background:#f5f8fc;border-radius:8px;padding:12px 16px;margin-top:8px;font-size:12px;color:var(--muted)}.day-controls label{font-weight:600;color:var(--ink)}.day-controls input{width:100%;min-height:44px;accent-color:var(--blue);cursor:pointer;margin:0}.day-values{grid-column:1/-1;font-variant-numeric:tabular-nums;color:#3f5570}.daily-table{max-height:360px;overflow:auto;border:1px solid var(--line);border-radius:6px}.daily-table thead{position:sticky;top:0}.status{min-height:20px;color:var(--muted);font-size:12px}.mobile-chart{display:none}.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
@media(max-width:1000px){main{padding:24px}.number{font-size:28px}.card{padding:18px 15px}.card:first-child{padding-top:16px}header{padding:30px}.panel{padding:22px}}@media(max-width:760px){.desktop-chart{display:none}.mobile-chart{display:block}.mobile-chart svg text{font-size:15px}.two svg text{font-size:20px}.two svg .bar-label{font-size:18px}main{padding:18px 16px}header{padding:24px 22px;border-radius:12px}header:after{font-size:70px;right:15px;top:10px}h1{font-size:31px;margin-top:15px}.subtitle{font-size:14px}.meta{font-size:12px;gap:7px 14px}.cards{grid-template-columns:1fr 1fr;gap:12px}.card{padding:18px 16px}.card:first-child{padding-top:16px}.number{font-size:29px}.number small{display:block;margin-left:0;font-size:12px;line-height:1.1;margin-top:2px}.two,.insights{grid-template-columns:1fr;gap:0}.insights{gap:14px}.panel{padding:20px 16px}.mast{gap:12px;align-items:center;margin-bottom:18px}.brand{font-size:11px;letter-spacing:0;gap:7px}.brand small{font-size:8px;letter-spacing:1px}.brandmark{width:27px;height:27px}.actions{gap:8px}button{padding:10px;font-size:12px}button svg{display:none}.panel-head{gap:10px}h2{font-size:18px}.summary{font-size:15px}.notice{padding:12px 14px}.day-controls{grid-template-columns:1fr}.day-values{grid-column:auto}.contents a{padding:10px;font-size:12px}.legend{gap:12px}.foot{font-size:12px}}@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*,*:before,*:after{transition:none!important;animation:none!important}}@media print{body{background:white}main{padding:0;max-width:none}button,.contents,.day-controls,.skip{display:none}header{print-color-adjust:exact;background:#142d4e!important;color:white!important}.panel,.card,.insight{break-inside:avoid;box-shadow:none}details{display:none}.notice{background:#fffbf0}h1{font-size:29px}.cards{gap:8px}.card{padding:13px}.number{font-size:27px}.panel{margin-top:16px;padding:20px}.foot{font-size:10px}}
</style></head><body><a class="skip" href="#overview">跳到分析正文</a><main>
<div class="mast"><span class="brand"><svg class="brandmark" viewBox="0 0 34 34" fill="none" aria-hidden="true"><rect x="1" y="1" width="32" height="32" rx="7" stroke="#1e40af" stroke-width="1.5"/><path d="M7 24L14 12L20 18L27 8" stroke="#1e40af" stroke-width="2"/><path d="M7 28H27" stroke="#a1b4d1"/></svg><span>运行数据分析<small>GRID DATA INSIGHT</small></span></span><span class="actions"><button class="primary" onclick="downloadEvidence()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4"/></svg>导出数据</button> <button onclick="window.print()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M7 8V3h10v5M7 17H4V9h16v8h-3M7 14h10v7H7z"/></svg>打印报告</button></span></div>
<header><div class="eyebrow">SUMMER ELECTRICITY REVIEW · 2026</div><span class="badge">实际MCP调用 · 合成数据演练</span><h1 style="margin-top:14px">今夏用电情况分析</h1><p class="subtitle">用户问题：今夏全国的用电情况如何？</p><div class="meta"><span>本期 2026.06.01—08.31</span><span>同期 2025.06.01—08.31</span><span>分析对象 全国合成范围（虚构省甲＋省乙）</span></div></header>
<div class="notice"><strong>真实全国数据尚未具备，当前无法给出真实全国用电结论。</strong>本页使用已由MCP返回并完成核对的合成数据，展示完整的数据发现、请求拆解与分析链路。所选6—8月窗口为本次演练口径；全部数值不得作为实际电网事实引用。</div>
<nav class="contents" aria-label="报告章节"><a href="#overview"><em>01</em>分析概览</a><a href="#load"><em>02</em>负荷走势</a><a href="#energy"><em>03</em>用电结构</a><a href="#quality"><em>04</em>数据边界</a></nav><div class="section-label" id="overview">01 / ANALYSIS OVERVIEW</div><section class="summary"><strong>基于合成数据的回答：</strong>本期最大负荷为 <strong>@@PEAK@@ MW</strong>，出现在 <strong>@@PEAK_TIME@@</strong>；期间用电量为 <strong>@@ENERGY_DISPLAY@@亿kWh</strong>，最大负荷同比 <strong>@@PEAK_YOY@@%</strong>，用电量同比 <strong>@@ENERGY_YOY@@%</strong>。@@DAYS@@个自然日的数据覆盖完整，可分析日变化和同期差异。多年历史基准覆盖不足，无法判断全部历史创新高情况。</section>
<div class="cards"><div class="card"><div class="label">最大负荷</div><div class="number">@@PEAK@@ <small>MW</small></div><div class="note">@@PEAK_TIME@@，最早发生时刻</div></div><div class="card"><div class="label">期间用电量</div><div class="number">@@ENERGY_DISPLAY@@ <small>亿kWh</small></div><div class="note">原始累计 @@ENERGY@@ MWh</div></div><div class="card"><div class="label">同口径同比</div><div class="number positive">@@ENERGY_YOY@@<small>%</small></div><div class="note">峰值负荷同比 @@PEAK_YOY@@%</div></div><div class="card"><div class="label">本期完整日组</div><div class="number">@@DAYS@@ <small>/ @@DAYS@@ 日</small></div><div class="note">@@SAMPLES@@个有效15分钟采样点</div></div></div>
<section class="panel" id="load"><div class="figure-number">02 / LOAD PROFILE</div><div class="panel-head"><div><h2>负荷日变化</h2><p>浅色带为本期每日最小至最大负荷；虚线按同月同日对应上年峰值。</p></div><span class="badge">完整覆盖</span></div><div class="legend"><span style="--c:#2459bd">本期日最大</span><span style="--c:#b57614">本期样本均值</span><span class="dashed" style="--c:#7286a3">上年同日日最大</span></div>@@DAILY@@<div class="day-controls"><label for="day-select">逐日查看数据</label><input id="day-select" type="range" min="0" max="91" value="0" aria-label="选择分析日期"><output id="day-values" class="day-values" aria-live="polite"></output></div><details><summary>查看每日负荷数据表</summary><div class="daily-table" tabindex="0" role="region" aria-label="每日负荷数据表"><table><thead><tr><th>日期</th><th>本期最大 MW</th><th>本期最小 MW</th><th>本期均值 MW</th><th>上年日最大 MW</th></tr></thead><tbody>@@DAILY_TABLE@@</tbody></table></div></details><div class="chart-note">悬停图表可查看每日数值。均值为有效采样算术平均；极值基于15分钟源采样，不代表连续时间极值。</div></section>
<div class="two" id="energy"><section class="panel"><div class="figure-number">03 / ELECTRICITY CONSUMPTION</div><h2>月度用电量</h2><p>各月使用相同范围的增量电量累计，按自然月分别统计。</p><div class="legend"><span style="--c:#2459bd">2026年</span><span style="--c:#7286a3">2025年</span></div>@@MONTHLY@@<div class="chart-note">展示换算：MWh ÷ 100,000 = 亿kWh。3个月累计与期间总量已核对一致。</div></section><section class="panel"><div class="figure-number">SCOPE / PEAK COMPARISON</div><h2>总范围与省级峰值</h2><p>各自峰值发生时刻不同，应分别解释。</p><div class="legend"><span style="--c:#2459bd">同一口径独立对象的期间峰值</span></div>@@PEAKS@@<div class="chart-note">两省各自峰值之和为@@PROVINCE_SUM@@ MW；总范围实际峰值由同一时刻两省负荷汇总取得，为@@PEAK@@ MW。</div></section></div>
<div class="insights"><div class="insight"><div class="label">持续高于指定基准</div><h3>@@ABOVE_DAYS@@个日期，@@ABOVE_COUNT@@个采样点</h3><p>本期有@@ABOVE_DAYS@@个日期出现过超过上年同季峰值@@BASELINE@@ MW的采样点。“有过超阈值的日期数”不表示全天持续超阈值。</p></div><div class="insight"><div class="label">逐次抬升与历史口径</div><h3>相对指定基准，严格抬升@@RECORDS@@次</h3><p>以上年同季最大值为起点，按时间依次比较并更新峰值，得到@@RECORDS@@次抬升。它与固定阈值的超越点数不同；不能改称全部历史纪录。</p></div></div>
<section class="panel" id="quality"><div class="figure-number">04 / DATA COVERAGE & LIMITS</div><h2>当前不能支持的结论</h2><p>完整同口径的本期与同期数据用于上方计算；以下输入保留原缺口，不以零补齐。</p><div class="table-wrap"><table><thead><tr><th>输入</th><th>MCP状态</th><th>有效 / 预期采样</th><th>原因</th></tr></thead><tbody>@@GAPS@@</tbody></table></div><details><summary>查看数据来源与验证边界</summary><p>由本地MCP client完成工具发现、参数提交和回应记录；本次由Codex承担需求拆解与结果解释。数值来自实际MCP回应，应用脚本进行可重复计算核对。正式capstone项目的自主拆解尚未验收。</p><p>本期与同期的对象、指标、单位和粒度一致；未知对象、GW口径对象以及发电量未替代所需的用电指标。部分历史、缺测与源失败分别处理。</p><pre>@@PROVENANCE@@</pre></details></section>
<footer class="foot">单文件离线报告 · 无外部脚本、字体或网络依赖 · 图表数据与对应请求参数已嵌入，可通过页面顶部导出。<br>本报告用于网关与智能体应用的数据链路验证，数值全部为合成场景。真实全国数据未接通。</footer>
<div id="action-status" class="status" role="status"></div><script type="application/json" id="evidence">@@JSON@@</script><script>const pageData=JSON.parse(document.getElementById('evidence').textContent);const daySelect=document.getElementById('day-select');function showDay(){const i=Number(daySelect.value),p=pageData.daily_load[i],q=pageData.prior_daily_load[i],f=v=>Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});document.getElementById('day-values').textContent=p.window_start.slice(0,10)+' ｜最大 '+f(p.statistics.max.value)+' MW · 最小 '+f(p.statistics.min.value)+' MW · 均值 '+f(p.statistics.mean)+' MW · 上年日最大 '+f(q.statistics.max.value)+' MW';document.querySelectorAll('.day-marker').forEach(line=>{const x=Number(line.dataset.left)+i*Number(line.dataset.plotw)/(pageData.daily_load.length-1);line.setAttribute('x1',x);line.setAttribute('x2',x);});daySelect.setAttribute('aria-valuetext',p.window_start.slice(0,10));}daySelect.max=pageData.daily_load.length-1;daySelect.addEventListener('input',showDay);showDay();document.querySelectorAll('#load svg').forEach(svg=>svg.addEventListener('click',e=>{const box=svg.getBoundingClientRect(),marker=svg.querySelector('.day-marker');daySelect.value=Math.max(0,Math.min(daySelect.max,Math.round(((e.clientX-box.left)*svg.viewBox.baseVal.width/box.width-Number(marker.dataset.left))/Number(marker.dataset.plotw)*(pageData.daily_load.length-1))));showDay();}));function downloadEvidence(){const text=document.getElementById('evidence').textContent;const url=URL.createObjectURL(new Blob([text],{type:'application/json;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='用电分析-MCP页面数据.json';a.click();document.getElementById('action-status').textContent='已准备页面数据JSON文件。';setTimeout(()=>URL.revokeObjectURL(url),1000)}</script>
</main></body></html>'''
    replacements = {'@@PEAK@@': f"{m['current_peak']:,.0f}", '@@ENERGY_DISPLAY@@': f"{m['energy_MWh']/100000:,.2f}",
                    '@@PROVINCE_SUM@@': f"{m['province_peak_sum']:,.0f}", '@@BASELINE@@': f"{m['prior_peak']:,.0f}",
                    '@@PEAK_TIME@@': f"{datetime.fromisoformat(m['current_peak_time']).month}月{datetime.fromisoformat(m['current_peak_time']).day}日 {datetime.fromisoformat(m['current_peak_time']):%H:%M}",
                    '@@PEAK_YOY@@': f"{m['peak_yoy_percent']:+.2f}", '@@ENERGY_YOY@@': f"{m['energy_yoy_percent']:+.2f}",
                    '@@DAYS@@': str(len(daily)), '@@SAMPLES@@': f"{rows[0]['result']['calculation']['valid_points']:,}",
                    '@@ABOVE_DAYS@@': str(m['above_prior_season_peak_days']), '@@ABOVE_COUNT@@': str(m['above_prior_season_peak_samples']),
                    '@@RECORDS@@': str(m['strict_record_raise_count']), '@@ENERGY@@': f"{m['energy_MWh']:,.0f}", '@@DAILY@@': '<div class="desktop-chart">'+daily_svg+'</div><div class="mobile-chart">'+daily_mobile_svg+'</div>', '@@MONTHLY@@': monthly_svg,
                    '@@PEAKS@@': peak_svg, '@@GAPS@@': ''.join(gap_rows), '@@DAILY_TABLE@@': daily_table, '@@JSON@@': json_payload,
                    '@@PROVENANCE@@': escape(json.dumps({'source_request_ids': ids, 'checks_passed': len(facts['checks']),
                        'actual_source_status': 'unavailable', 'origin': 'synthetic', 'all_history_record_supported': False}, ensure_ascii=False, indent=2))}
    for old,new in replacements.items():
        html = html.replace(old,new)
    return html


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-dir', type=Path, default=Path('docs/validation/agent-demand-session'))
    parser.add_argument('--output', type=Path, default=Path('docs/validation/agent-demand-session/今夏用电分析.html'))
    args = parser.parse_args()
    html = render(args.evidence_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding='utf-8')
    print(args.output.resolve())


if __name__ == '__main__':
    main()
