#!/usr/bin/env python3
"""Local evidence-based triage of declarations absent from the SQLite import; no remote reads."""
from collections import Counter,defaultdict
import csv
import json
from pathlib import Path
import re
import sqlite3

OUT=Path('docs/validation/missing-business-subset-2026-10-25')
META=Path('runtime/sqlite/offline-baseline-20261026/metadata.sqlite').resolve()
HISTORY=Path('runtime/dameng/primary-rowcounts.json')
DECISIONS=Path('docs/validation/sqlite-capacity-2026-10-23/all-table-decisions.csv')

# These are reviewed business candidates, not automatic export instructions.
PRIORITIES={
 'SG_DEV_ACLINE_P':('P0','计算模型','线路总R/X、明确全线电容及载流量；ID覆盖和单位/版本需核对'),
 'SG_DEV_PWRTRANSFM_P_EXTEND':('P0','计算模型','两绕组短路/空载试验、损耗、联结组；额定与试验基准需核对'),
 'SG_DEV_PWRTRANSFM_P_THRWINDING':('P0','计算模型','三绕组试验参数；高中/高低/中低容量基准需核准'),
 'SG_DEV_GENERATOR_P':('P0','计算模型','机组P_MAX/P_MIN/Q_MAX/Q_MIN/PF；用于输入约束，不等于当前可用能力'),
 'SG_CON_SECTION_R_CONSTITUTE':('P0','断面','成员设备、量测点、量测类型、RATIO/SYMBOL，补断面组成缺口'),
 'SG_CON_SECTION_P_LIMITS':('P0','断面','断面上下限及动态限值引用；运行边界适用条件需核对'),
 'SG_CON_SECTION_CONDITIONBORDER':('P0','断面','断面边界条件CODE/FORMULA，防止限额脱离运行方式'),
 'SG_CON_SECTION_DYNLIMIT':('P0','断面','断面动态变量CODE/FORMULA，补动态限值引用链'),
 'SG_DEV_BUSBAR_P':('P1','模型与资源补充','母线电压告警/边界表达式；并非母线阻抗参数'),
 'SG_DEV_GENERATOR_P_WIND':('P1','模型与资源补充','风机技术参数与调节/耐受能力；完整字段用途和单位需核准'),
 'SG_DEV_GENERATOR_P_PHOTOVOLTAIC':('P1','模型与资源补充','逆变器额定容量/数量/功率因数等；容量单位与聚合层级需核准'),
 'SG_DEV_BUSBAR_R_SHUNTCAPACITOR':('P1','模型与资源补充','母线与已有并联电容器目录的连接关系，需核对当前接线'),
 'SG_DEV_BUSBAR_R_SHUNTREACTOR':('P1','模型与资源补充','母线与已有并联电抗器目录的连接关系，需核对当前接线'),
 'SG_CON_EQLOAD_R':('P1','模型与资源补充','追溯已有等值负荷的成员，不自动生成新的电气等值'),
 'SG_DEV_SYNCCONDENSER_P':('P1','模型与资源补充','调相机无功上下限及正/零序参数；适用状态和单位需核准'),
 'SG_DEV_BREAKER_H_SIGNALCHANGE':('P1','运行事件','断路器变位TIME/STATUS_VALUE/来源；还需基准状态，不能仅凭事件还原任意时点'),
 'SG_DEV_DIS_H_SIGNALCHANGE':('P1','运行事件','隔离开关变位；状态码、基准和完整性需核准'),
 'SG_EVN_OUTAGEPLAN_B_DAY':('P1','检修计划','日前计划申请/批准/实际时间、状态和风险；计划不等于已发生停电'),
 'SG_EVN_OUTAGEPLAN_R_DAY_DEV':('P1','检修计划','PLAN_ID_D关联具体停电设备及厂站，核对多态DEV_TYPE'),
 'SG_EVN_OUTAGEPLAN_B_MONTH':('P1','检修计划','月计划、调整和实际时间，区分版本与时间语义'),
 'SG_EVN_OUTAGEPLAN_R_MONTH_DEV':('P1','检修计划','PLAN_ID_M关联设备及厂站'),
 'SG_EVN_OUTAGEPLAN_B_YEAR':('P1','检修计划','年计划及状态/风险，用于资源安排和检修比较'),
 'SG_EVN_OUTAGEPLAN_R_YEAR_DEV':('P1','检修计划','PLAN_ID_Y关联设备及厂站'),
 'SG_CON_CPSMCASE_H_CASE_2024':('P1','市场版本','仅91条历史统计，含CASEPUBTIME/CASE_ID等，可核对历史发布可见性；不外推其它年份'),
 'SG_CON_CPSMCASE_H_CASEMONITOR_2024':('P1','市场版本','仅7条历史统计，可辅助方案运行/版本核查；与CASE_ID关系需核对'),
 'SG_ORG_DCC_B':('P1','业务组织','调控中心ID/NAME/LEVEL/PARENT_ID等业务字段白名单；沿用不整表导出凭据配置的决定'),
}
SIDE_REVIEW={
 'SG_DEV_SHUNTCAPACITOR_P':'正/零序R/X及电压边界；有效表定义缺失/失效，需核准权威版本再补',
 'SG_DEV_SHUNTREACTOR_P':'正/零序R/X及电压边界；有效表定义缺失/失效，需核准权威版本再补',
 'SG_CON_SECTION_P_LIMIT':'历史限值/生效时间等字段；需与P_LIMITS分工核准，不自动合并',
}
VERIFY_DECLARATIONS={
 'SG_CON_ESUNIT_B_EXTEND':'储能单元技术档案，未获历史源表存在性证据',
 'SG_CON_ES_B_EXTEND':'储能电站补充参数，未获历史源表存在性证据',
 'SG_CON_CONTROLAREA_R_ACLINE':'控制区联络线成员，历史统计为零，先查是否当前已维护',
}


def annual(name):return bool(re.search(r'_(?:19\d\d|20\d\d)$',name))


def category(name,label):
    if annual(name):return '年度分表（不等于大表）'
    if name.startswith(('SG_PRT_','SG_SCS_','SG_HVDC_','SG_ACPRO_','SG_DCPRO_','SG_DEPRO_','SG_ACC_')):
        return '保护/稳控/专用控制'
    if name.startswith(('SG_SYS_','SG_APP_','SG_AUT_','SG_SSD_','SG_RPT_','SG_ORG_EMPLOYEE_')):
        return '平台/权限/文件/二次设备管理'
    if name.startswith(('SG_DEV_','SG_CON_')) and ('参数' in label or '交流场' in label or re.search(r'_(?:P|R_M)(?:_|$)',name)):
        return '设备/电气/动态参数与边界'
    if re.search(r'_(?:H\d*|F|L)(?:_|$)',name) or re.search('变位|越限|检修|停电|预测|计划|历史|事件',label):
        return '非年度事件/计划/预测/历史'
    if name.startswith('SG_R_DATAASSET_') or re.search(r'_R(?:_|$)',name) or re.search('关联|构成|成员',label):
        return '业务关系/成员/映射'
    if re.search(r'_S(?:_|$)',name) or '统计' in label:return '业务统计结果'
    return '其它业务/用途待核准'


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(META.as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        imported={r['source_table']:dict(r) for r in c.execute('SELECT * FROM _dg_tables')}
        def physical(name):return imported[name]['physical_name']
        definitions=[dict(r) for r in c.execute('SELECT * FROM "'+physical('SG_META_TABLE')+'"')]
        properties=[dict(r) for r in c.execute('SELECT * FROM "'+physical('SG_META_PROPERTY')+'"')]
    active={r['TABLE_NAME_ENG']:r for r in definitions if r.get('EFFECT_FLAG')=='Y'}
    all_defs=defaultdict(list);fields=defaultdict(list)
    for r in definitions:all_defs[r['TABLE_NAME_ENG']].append(r)
    for r in properties:
        if r.get('EFFECT_FLAG')=='Y':fields[r['TABLE_NAME_ENG']].append(r)
    counts=json.loads(HISTORY.read_text())
    with DECISIONS.open() as f:
        decisions={r['table']:r for r in csv.DictReader(f) if r['schema']=='SG_DATACENTER'}
    rows=[]
    for name in sorted(set(active)-set(imported)):
        r=active[name];count=counts.get(name);old=decisions.get(name,{})
        rows.append({'table':name,'label':r.get('TABLE_NAME_CHN') or '',
            'category':category(name,r.get('TABLE_NAME_CHN') or ''),'annual_partition':annual(name),
            'partition_year':int(name[-4:]) if annual(name) else None,
            'source_scan_evidence':'historical_positive' if count is not None and count>0 else 'historical_zero' if count==0 else 'not_seen_in_historical_scan',
            'historical_metadata_row_count':count,'historical_source_used_bytes':int(old['source_used_bytes']) if old.get('source_used_bytes') else None,
            'active_field_definition_count':len(fields[name]),'previous_decision':old.get('decision'),
            'priority':PRIORITIES.get(name,('unranked','',''))[0],
            'business_domain':PRIORITIES.get(name,('','',''))[1],
            'candidate_purpose':PRIORITIES.get(name,('','',''))[2]})
    selected=[r for r in rows if r['priority']!='unranked']
    assert len(rows)==2764 and len(selected)==26
    assert all(r['historical_metadata_row_count']>0 for r in selected)
    outside=[]
    for name,purpose in SIDE_REVIEW.items():
        assert name not in active and name not in imported and counts.get(name,0)>0
        outside.append({'table':name,'label':next((r['TABLE_NAME_CHN'] for r in all_defs[name] if r.get('TABLE_NAME_CHN')),name),
            'effective_flags':sorted({str(r.get('EFFECT_FLAG')) for r in all_defs[name]}),
            'historical_metadata_row_count':counts[name],'active_field_definition_count':len(fields[name]),'purpose':purpose})
    verify=[{'table':n,'label':active.get(n,{}).get('TABLE_NAME_CHN'),
        'historical_metadata_row_count':counts.get(n),'purpose':purpose} for n,purpose in VERIFY_DECLARATIONS.items()]
    report={'status':'local_evidence_triage_complete','scope':'Active SG_META_TABLE declarations absent from the current import',
        'missing_active_declarations':len(rows),'annual_partitions':sum(r['annual_partition'] for r in rows),
        'nonannual_tables':sum(not r['annual_partition'] for r in rows),
        'source_evidence_counts':dict(Counter(r['source_scan_evidence'] for r in rows)),
        'category_counts':dict(Counter(r['category'] for r in rows)),
        'annual_year_counts':dict(sorted(Counter(r['partition_year'] for r in rows if r['annual_partition']).items())),
        'year_family_source_evidence':{label:dict(Counter(r['source_scan_evidence'] for r in rows if r['annual_partition']==flag)) for label,flag in [('annual',True),('nonannual',False)]},
        'reviewed_business_subset':{'tables':len(selected),'annual_tables':sum(r['annual_partition'] for r in selected),
            'historical_metadata_rows_sum':sum(r['historical_metadata_row_count'] for r in selected),
            'historical_source_used_bytes_sum':sum(r['historical_source_used_bytes'] or 0 for r in selected),
            'priorities':dict(Counter(r['priority'] for r in selected)),
            'business_domains':dict(Counter(r['business_domain'] for r in selected))},
        'selected':selected,'outside_active_definition_candidates':outside,'needs_existence_or_nonempty_check':verify,
        'evidence':{'definitions':'current SQLite SG_META_TABLE/SG_META_PROPERTY',
            'row_counts':'runtime/dameng/primary-rowcounts.json; TABLE_ROWCOUNT metadata function, not COUNT(*)',
            'sizes':str(DECISIONS)+'; historical source used pages including source layout, not predicted SQLite/export size'},
        'limitations':['No source database connection or import performed','Historical positive/zero is not current availability',
            'Annual naming does not establish table size, actual date coverage or business validity',
            'Unranked does not mean useless; selected subset is tied to currently discussed business needs',
            'Effective table declarations are not an exhaustive inventory of useful source tables']}
    (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    for filename,data in [('all-missing-classified.csv',rows),('priority-business-subset.csv',selected)]:
        with (OUT/filename).open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(data)
    print(json.dumps({k:report[k] for k in ['missing_active_declarations','annual_partitions','nonannual_tables','source_evidence_counts','category_counts','reviewed_business_subset']},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
