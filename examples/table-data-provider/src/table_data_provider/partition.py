"""One toolset for the table-provider example.

Tools in this toolset stay together and use the same selection level.
"""

TOOLSET = {
    'id': 'table_catalog',
    'title': '数据表目录与读取',
    'description': '数据方数据库的可见表、字段和参数绑定记录读取；不提供任意SQL。',
    'level': 'business',
    'tools': ('catalog_list_tables', 'catalog_describe_table', 'catalog_read_rows'),
}


def tool_names():
    return list(TOOLSET['tools'])
