"""Indexes that match the predicates published tools actually execute."""
from grid_database.database.drivers import quote


def access_index_columns(names):
    """Return leading-column indexes for tool predicates. Empty when the table has no such access."""
    have = set(names)
    if {'ID', 'MEAS_TYPE', 'CREATE_TIME'} <= have:
        return [tuple(column for column in ('ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'CREATE_TIME') if column in have)]
    if {'ID', 'DATE_TIME'} <= have and 'MEAS_TYPE' not in have:
        return [tuple(column for column in ('ID', 'DATE_TIME', 'DATASOURCE_ID') if column in have)]
    return []


def ensure_table_access_indexes(connection, table, names):
    """Create missing tool-access indexes. Existing indexes are left in place."""
    created = []
    for columns in access_index_columns(names):
        name = 'idx_tool_' + table
        connection.execute(
            'CREATE INDEX IF NOT EXISTS ' + quote(name) + ' ON ' + quote(table)
            + ' (' + ','.join(quote(column) for column in columns) + ')')
        created.append(columns)
    return created


def ensure_database_access_indexes(connection):
    """Add tool-access indexes for every physical snapshot table that needs one."""
    created = []
    tables = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '\\_dg_%' ESCAPE '\\'")]
    for table in tables:
        info = connection.execute('PRAGMA table_info(' + quote(table) + ')').fetchall()
        names = [row[1] for row in info]
        if not access_index_columns(names):
            continue
        before = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", ('idx_tool_' + table,)).fetchone()
        ensure_table_access_indexes(connection, table, names)
        if before is None:
            created.append(table)
    connection.commit()
    return created
