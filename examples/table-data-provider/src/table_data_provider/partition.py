"""Table-provider toolsets. Tools in one toolset stay at the same selection level."""

TOOLSET = {
    'id': 'table_catalog',
    'title': '数据表目录与读取',
    'description': '数据方数据库的可见表、字段和参数绑定记录读取；不提供任意SQL。',
    'level': 'business',
    'tools': ('catalog_list_tables', 'catalog_describe_table', 'catalog_read_rows'),
}

# Native names are not gateway tool names. The gateway maps this slice onto query_source_records.
NATIVE = {
    'id': 'table_records',
    'title': '表记录读取',
    'description': '按表引用读取记录的原生工具。名称和字段不是网关工具，不提供任意SQL。',
    'level': 'business',
    'version': '1.0.0',
    'tools': ('native_records',),
}


def tool_names():
    return list(TOOLSET['tools'])


def mcp_tool_names():
    return [*TOOLSET['tools'], *NATIVE['tools']]
