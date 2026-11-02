"""原生只读SQL数据工具实现。"""
from ..shared import (ANNOTATIONS, Result, bind_implementations, current_context, tool_definition)

@tool_definition(annotations=ANNOTATIONS)
async def execute_readonly_sql(sql: str, tables: dict[str, str], parameters: dict | list | None=None, max_rows: int=200, expected_query_ref: str | None=None) -> Result:
    """仅当已发布工具没有对应业务操作时，才执行与prepare_readonly_sql同结构的原生只读SQL。对象、区域、指标曲线、统计、气象观测和目录检索应使用各自工具，不在这里重写其查询。确需原生SQL时，先 describe_data_table，谓词对齐 index_use 的前缀，不要对索引列套 CAST、SUBSTR、DATE。与索引顺序不一致的 GROUP BY 或 ORDER BY 仍可能扫描并建临时树。可带expected_query_ref校验SQL/参数/快照；结果columns＋数组rows保留同名列，truncated/whole_result_returned仅描述提交SQL的结果，不证明全表/单位/业务口径。结果超行数/2MB为partial；时间超限报告query_timeout。无扫描策略拦截；禁止写入、外部文件和未绑定表。"""
    context = current_context()
    return await context.execute('execute_readonly_sql', sql=sql, tables=tables, parameters=parameters, max_rows=max_rows, expected_query_ref=expected_query_ref)

@tool_definition(annotations=ANNOTATIONS)
async def prepare_readonly_sql(sql: str, tables: dict[str, str], parameters: dict | list | None=None, max_rows: int=200) -> Result:
    """高级数据探索入口的预检。仅当没有已发布工具表达该请求时使用；对象、曲线、统计、气象和目录不要在这里重写。tables把SQL局部表名绑定到已发现table_ref，如{'g':'SG_DATACENTER.SG_CON_PWRGRID_B'}，SQL可写SELECT g.ID FROM g WHERE g.ID=:id；parameters={'id':'源ID'}，也支持?位置列表。支持SELECT/WITH、CTE、子查询、窗口函数、UNION和原生多表关联。返回计划/来源/query_ref，不执行结果查询。谓词须对齐 index_use 前缀。已发布工具的查询性能由网关处理，不在本工具内改写。max_rows为执行返回上限1..1000，单次2MB；源库只读且只能访问已绑定来源。当前仅SQLite发布，不代表达梦方言已实现。"""
    context = current_context()
    return await context.execute('prepare_readonly_sql', sql=sql, tables=tables, parameters=parameters, max_rows=max_rows)

def load(gateway, contract):
    return bind_implementations(gateway, [execute_readonly_sql, prepare_readonly_sql], contract)
