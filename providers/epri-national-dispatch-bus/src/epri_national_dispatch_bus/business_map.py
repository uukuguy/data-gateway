"""A navigable provider-owned map: business domains, source evidence, and routes."""
import json
from .guidance import SELF_DESCRIPTION

from .daily_features import ROUTE as DAILY_ROUTE

def business_map():
 return {
  'version':'national-business-map/1','title':'国调电网运行数据业务地图',
  'scope':'业务领域、源目录和访问路线；已配置工具/索引不定义全源边界。每条指标的含义、对象、数据源、覆盖及单位以其源证据为准。',
  'business_regions_origin':'gateway_navigation; not a formal classification supplied by the national bus',
  'source_object_attribute':'SG_META_OBJECT.CATEGORY is an object-type attribute, not the business indicator hierarchy',
  'business_regions':json.loads(SELF_DESCRIPTION['runtime_rules']['business_indicator_families']),
  'ownership':{
   'metric':'以对象类型和指标编码共同定位。metric_owner 给出归属和方法，登记表名不代表层级或计算规则。',
   'grid':'电网层级看 LEVEL 和 PARENT_ID。机组 ST_ID 指向电厂，电厂 CONNECTIVE_PG_ID 指向接入电网。',
   'equipment':'断面按 GRID_ID 归网。交流线路段的 GRID_ID 指向线路。线端、线路、变压器、绕组分别取数，ST_ID 按原码区分电厂和变电站。',
   'dc':'换流器 DCPOLE_ID 指向直流极，POLE_ID 指向极系统。直流线路 DCSYSTEM_ID 只接受系统编码。relation_gaps 不可用于推导归属。',
   'verification':'query_national_model_records 显式 access_mode=source 时按目标表批量核对一跳引用，最多追加六次读取。只将 target_verified=true 视为目标存在。组织和未知格式不回查，缺失和不唯一见 relation_gaps。',
   'storage':'储能单元 ST_ID 指厂站，EESUNITG_ID 指单元组。厂站和单元组是两种关系。',
   'endpoints':'联络线 PG1、PG2 是首末端电网。直流系统 SEND_PG、RECEIVE_PG 是送受端电网，与所属电网 PG_ID 分开。端点不决定量测正负号。',
   'dispatch':'电厂 DCC_ID 与机组 DISPATCH_ORG_ID 表示调度机构，不能代替电网归属。对象关系不构成求和公式。'},
  'dimensions':[
   {'name':'业务指标','question':'测什么、什么口径','source':'SG_SYS_MEAS_B','lookup':{'tool':'search_national_directory','kind':'metrics'},'keys':['MEAS_ID','NAME_CHN','DESCR','TABLE_NAME_ENG','OBJ_ID','GEN_TYPE','OWNER']},
   {'name':'对象类型','question':'哪类电网实体','source':'SG_META_OBJECT','lookup':{'tool':'search_national_directory','kind':'types'},'keys':['CODE','NAME_CHN','NAME_ENG','CATEGORY'],'relation':'SG_META_OBJECT.CODE → SG_META_TABLE.OBJECT_CODE；CATEGORY来自源，不是指标分类'},
   {'name':'具体对象','question':'哪一个电网、厂站或设备','lookup':{'tool':'query_national_model_records'},'keys':['ID','NAME','所属关系'],'relation':'使用源编码与实际关联；重名不选第一项，组织未授权不借内网替代'},
   {'name':'存储与年份','question':'数据放在哪里、哪个分区','source':'SG_META_TABLE','lookup':{'tool':'search_national_directory','kind':'tables'},'keys':['TABLE_NAME_ENG','TABLE_NAME_CHN','OBJECT_CODE'],'relation':'按object_code或源表族限定，再查fields；目录登记不证明数值覆盖'},
   {'name':'字段与时间语义','question':'怎样解释记录','source':'SG_META_PROPERTY','lookup':{'tool':'search_national_directory','kind':'fields'},'keys':['PROPERTY_NAME_ENG','PROPERTY_NAME_CHN','DATA_TYPE'],'relation':'日期/时间字面量与量测RPC毫秒分开；宽表槽位、雨量累计时段、单位须有契约'},
   {'name':'数据源与数值证据','question':'哪个来源在原窗口确有数值','lookup':{'tool':'discover_national_measurements'},'keys':['method','object_ids','metric_id','data_source_id','start_time','end_time','sample_minutes'],'relation':'连接标签不是数据源编码；多个实际来源分别查询，不合并成单一曲线'}],
  'routes':[
   {'name':'业务目标解析','entry':'discover_national_bus','arguments':['business_goal','object_type','object_name','business_scope','start_time','end_time'],'result':'business_resolution提供源定义、歧义/缺失项及有条件的完整next_actions；适用所有同表已声明指标，不限示例'},
   dict(DAILY_ROUTE),
   {'name':'原始量测','when':'实际方法适用于所选对象，且对象/指标/数据源已核实','steps':['discover_national_measurements','prepare_national_measurement_query','fetch_national_measurements(background=true)','get_national_measurement_query','read_national_measurements'],'statistics':'完整任务point_count/aggregates；前10点只是展示'},
   {'name':'实况记录/结构化查询','when':'气象/台风等原始记录、源端聚合或专用路由未覆盖的已授权源表','steps':['search_national_directory(限定types/tables/fields/metrics)','prepare_national_query','advance_national_query(background=true)','get_national_query','read_national_result'],'statistics':'完整已保存结果或已核实源聚合；源page_size与本地展示limit独立'},
   {'name':'已有结果复用','when':'已有相同准确查询的任务引用','steps':['get对应任务','read对应结果'],'freshness':'是当时取源的快照；不能仅凭任务存在宣称最新。检查来源/范围/采样/契约及取源时间，过期后按原条件明确重取'},
   {'name':'索引与回源','when':'目录、对象或表绑定缺失、未完整、过期、零命中','steps':['核对当前源目录或实际表字段','同条件有界直查服务总线'],'rule':'索引只加速；网关适配/缓存状态不是源数据不存在的证据'}],
  'evidence_gates':['业务定义与口径','对象/指标/数据源身份','实际数值','时间/空间及分页覆盖','单位/质量/累计时段','完整计算及结果引用'],
  'failure_routes':{'parameter_rejected':'修正有明确原因的参数构造，不记为源无数据','source_failure':'保留请求/任务标识及源错误；不盲重试、不换日期','successful_empty':'仅报告该准确条件下空，核对合法替代路径与已观察绑定','incomplete_or_stale_catalog':'同条件回源，不能把未建索引当数据缺失'},
  'client_rule':'先看业务地图选择区域和目标，再读相关工具的精确参数及候选路径；不是按工具名猜，也不是把所有步骤全部执行。'}


DISPATCH_FIELDS = {
    'SG_CON_PLANT_B': 'DCC_ID', 'SG_CON_SUBSTATION_B': 'DCC_ID', 'SG_CON_SECTION_B': 'DCC_ID',
    'SG_DEV_GENERATOR_B': 'DISPATCH_ORG_ID', 'SG_CON_HVDCSYS_B': 'DISPATCH_ORG_ID',
    'SG_DEV_ACLINE_B': 'DISPATCH_ORG_ID',
}


def model_relations(table, page):
    from .directory_projection import CORE_TABLES, CODE_TO_CORE, object_code, resolve_reference
    if table not in CORE_TABLES:
        return page
    fields = list(CORE_TABLES[table]['relations'])
    if table in DISPATCH_FIELDS:
        fields.append(dict(source_field=DISPATCH_FIELDS[table], relation='dispatch_organization',
                           target_object_types=['0021']))
    links, gaps = [], []
    for index, (row, codes) in enumerate(zip(page['rows'], page['codes'], strict=True)):
        for rel in fields:
            field = rel['source_field']
            value, code = resolve_reference(rel, row, codes)
            if not value:
                continue
            if not code:
                gaps.append(dict(row_index=index, field=field, reason='unresolved_reference_type',
                                 expected_types=rel['target_object_types'], observed_type=object_code(value)))
                continue
            target = 'SG_ORG_DCC_B' if code == '0021' else CODE_TO_CORE[code][0]
            links.append(dict(row_index=index, field=field, relation=rel['relation'],
                              target_table=target, target_id=value, target_verified=False))
    if not links and not gaps:
        return page
    return {**page, 'object_relations': links, 'relation_gaps': gaps,
            'relation_scope': 'model_links_only_not_aggregation'}


def verify_model_targets(call, page):
    """Verify one hop for explicit live model reads. No recursive or organization lookups."""
    from collections import Counter, defaultdict
    from .directory_projection import CORE_TABLES, object_code
    from .operations import ident, literal
    from .source import BridgeError, query_sql

    links = page.get('object_relations', [])
    if not links:
        return page
    grouped = defaultdict(set)
    for link in links:
        table, value = link['target_table'], link['target_id']
        if table in CORE_TABLES and object_code(value) == CORE_TABLES[table]['object_type']:
            grouped[table].add(value)

    outcomes = {}
    max_calls = 6
    calls = 0
    for table, ids in sorted(grouped.items()):
        ordered = sorted(ids)
        for start in range(0, len(ordered), 100):
            batch = ordered[start:start+100]
            if calls >= max_calls:
                outcomes.update(((table, v), 'target_lookup_budget') for v in batch)
                continue
            calls += 1
            sql = (f"SELECT ID FROM SG_DB:{ident(table)} WHERE ID IN "
                   f"({','.join(map(literal, batch))}) ORDER BY ID")
            try:
                result = query_sql(call, table, ['ID'], sql, page_size=200,
                                   timeout_seconds=5, query_class='model_detail')
            except BridgeError:
                outcomes.update(((table, v), 'target_lookup_unavailable') for v in batch)
                continue
            hits = Counter(str(code.get('ID') or row.get('ID')) for row, code in
                           zip(result['rows'], result['codes'], strict=True))
            if (result.get('next_page') or result['reported_count'] != len(result['rows'])
                    or not hits.keys() <= set(batch)):
                outcomes.update(((table, v), 'target_lookup_incomplete') for v in batch)
                continue
            for value in batch:
                outcomes[table, value] = ('target_not_found' if not hits[value] else
                                          'target_not_unique' if hits[value] > 1 else 'verified')
    valid, gaps = [], list(page.get('relation_gaps', []))
    for link in links:
        state = outcomes.get((link['target_table'], link['target_id']))
        if state == 'verified':
            valid.append(dict(link, target_verified=True, verification='unique_target_id_in_live_page'))
        elif state is None:
            valid.append(dict(link, verification='outside_lookup_scope'))
        else:
            gaps.append(dict(row_index=link['row_index'], field=link['field'],
                             target_table=link['target_table'], reason=state))
    return dict(page, object_relations=valid, relation_gaps=gaps,
                target_lookup_calls=calls, relation_scope='model_links_only_not_aggregation')
