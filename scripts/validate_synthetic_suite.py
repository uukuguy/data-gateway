#!/usr/bin/env python3
"""Exercise normal gateway interfaces and independent accounting on synthetic data."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import time

from build_synthetic_suite import validate
from synthetic_business import analyze
from synthetic_grid_library import dump
from data_gateway.catalog import Catalog
from data_gateway.service import Gateway


def run(root):
    root=Path(root).resolve();started=time.monotonic()
    validate(root)
    report=analyze(root)
    gateway=Gateway(Catalog.from_file(root/'gateway.json'))
    try:
        models=gateway.discover_network_models()
        assert models['status']=='ok' and models['data']['count']==33,models
        report['model_count']=models['data']['count']
        left,right=report['comparison_window']
        start=left.replace(' ','T')+'+08:00';end=right.replace(' ','T')+'+08:00'
        expected=int((datetime.fromisoformat(right)-datetime.fromisoformat(left)).total_seconds()/60)
        report['gateway_checks']={}
        for scenario,reference in report['scenarios'].items():
            response=gateway.get_operation_statistics(queries=[dict(data_ref=f'business.SYN-NATIONAL.{scenario}.LOAD_MW',start_time=start,end_time=end)])
            assert response['status']=='ok',response
            result=response['data'][0]['result']
            assert result['status']=='ok' and result['data']['count']==expected,result
            assert abs(result['data']['max']['value']-reference['peak_load_mw'])<1e-6,result
            report['gateway_checks'][scenario]={'status':result['status'],'native_minute_samples':result['data']['count'],'peak_load_mw':result['data']['max']['value'],'peak_time':result['data']['max']['time']}
        obj=gateway.find_business_objects('grid',object_id='SYN-PROVINCE-0')['data']['objects'][0]['object_ref']
        metric=gateway.list_object_metrics(obj,measurement_id='LOAD_MW')['data']['metrics'][0]
        assert metric['unit']=='MW' and metric['query_options'][0]['metric_ref']['mapping_id']=='grid.minute'
        weather=gateway.query_grid_weather(obj,start,(datetime.fromisoformat(left).replace(hour=1)).isoformat()+'+08:00',source_id='synthetic:baseline')
        assert len(weather['data']['observations'])==4,weather
        route=gateway.find_transfer_routes('tie_line')['data']['routes'][0]['route_ref']
        transfer=gateway.query_transfer_plans(route,left[:10],source_id='synthetic:baseline')
        assert transfer['data']['plans'][0]['unit']=='MW' and len(transfer['data']['plans'][0]['slots'])==96,transfer
        report['native_business_checks']={'object_metric_discovery':True,'weather':True,'transfer_plan':True}
    finally:gateway.network_models.close()
    report['validation_seconds']=round(time.monotonic()-started,3)
    report['status']='passed' if report['accounting_checks_passed'] else 'failed'
    destination=root/'.cache/acceptance';destination.mkdir(parents=True,exist_ok=True)
    dump(destination/'business-report.json',report)
    scenarios=report['scenarios']
    lines=['# 合成迎峰度夏研究与专题示例','',
           '**完全虚构数据。用于研发验证，不是实际电网运行结论。**','',
           f'比较窗口：{left} 至 {right}（北京时间，左闭右开）。各方案按相同日期比较；正常场景另有完整夏季数据。','',
           '| 场景 | 最大需求 MW | 未供电量 MWh | 弃新能源 MWh | 需求响应 MWh |',
           '|---|---:|---:|---:|---:|']
    for key,value in scenarios.items():
        lines.append(f'| {key} | {value["peak_load_mw"]:,.2f} | {value["unserved_mwh"]:,.2f} | {value["curtailment_mwh"]:,.2f} | {value["demand_response_mwh"]:,.2f} |')
    improvement=scenarios['outage']['unserved_mwh']-scenarios['mitigated']['unserved_mwh']
    lines += ['',f'储能与需求响应干预减少未供电量 {improvement:,.2f} MWh。该对照只改变干预措施，天气、需求、设备退出和通道限额保持一致。',
              '', '## 七类分析主题与边界','',
              '- 迎峰度夏：比较高温、设备退出和干预方案的峰值需求及未供电量。',
              '- 供需平衡与保供：逐时验证常规出力＋新能源＋净受入＋储能＝需求－响应－未供负荷＋假设损耗。',
              '- 新能源消纳：分别统计可发、实发与弃电，不能把未发容量全部称为弃电。',
              '- 跨区互济：区分计划与实际交换，送端＝受端＋损耗；交易路线不是已验证的电气路径。',
              '- 检修与N−1：此表验证容量退出及机组可用容量；真实线路停运的潮流重分布由多环专项验证，不能把容量平衡当成N−1证明。',
              '- 储能与需求响应：按15分钟功率积分、充放电效率递推SOC，核验能量边界；响应是削减而非无成本转移。',
              '- 网损与运行效率：本季损耗来自显式假设公式；模型专项中的潮流损耗由求解器计算，两者不能混称。',
              '', '## 数据和调用','',
              '生产通用工具：find_business_objects → list_object_metrics → discover_metric_sources → query_object_series；统计使用 get_operation_statistics。气象与输电计划使用原有专用工具。',
              '既有适配器未覆盖的预测发布时间、输电检修、需求响应等扩展表，使用 search_data_catalog / describe_data_table / execute_readonly_sql；其表结构尚不代表真实后端已经支持。',
              '所有设备引用均来自同库模型；主时序为15分钟假设信号，分钟宽表使用零阶保持。SOC记录为区间结束状态。机组细节覆盖各场景首周和7月15—21日。',
              '报告由确定性开发验收器生成，无外网模型调用；不等于 Capstone 报告工作链端到端验收。','']
    (destination/'summer-analysis.md').write_text('\n'.join(lines))
    print(json.dumps({'status':report['status'],'models':report['model_count'],'seconds':report['validation_seconds'],'report':str(destination/'summer-analysis.md')},ensure_ascii=False),flush=True)
    if report['status']!='passed':raise AssertionError(report['checks'])
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,required=True)
    run(parser.parse_args().root)
