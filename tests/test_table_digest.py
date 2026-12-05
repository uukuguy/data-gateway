import json
import sqlite3
import tempfile
from pathlib import Path

import anyio
from data_gateway.default_installation import DIRECTORY
from data_gateway.service import Gateway
from data_gateway.toolset_runtime import ToolsetRuntime


def test_compact_description_and_explicit_details():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with sqlite3.connect(root / 'synthetic.db') as db:
            fields = ', '.join(f'C{i} VARCHAR' for i in range(23))
            db.executescript(f'''CREATE TABLE SG_CON_SUBSTATION_B (ID VARCHAR PRIMARY KEY, PG_ID VARCHAR, REGION VARCHAR, {fields});
                CREATE TABLE SG_DIC_REGION(CODE VARCHAR, NAME VARCHAR);
                CREATE TABLE SG_META_PROPERTY_DIC(TABLE_NAME TEXT, PROPERTY_NAME TEXT, DIC_TABLE_NAME TEXT, DIC_CODE TEXT, DIC_NAME TEXT);
                INSERT INTO SG_META_PROPERTY_DIC VALUES ('SG_CON_SUBSTATION_B', 'REGION', 'SG_DIC_REGION', 'CODE', 'NAME');''')
        config = root / 'gateway.json'
        config.write_text(json.dumps({'limits': {'cache_path': None}, 'data_environment': 'synthetic',
            'data_backend': 'database', 'database': {'driver': 'sqlite', 'origin': 'synthetic',
            'source_id': 'test', 'data_path': 'synthetic.db', 'schemas': ['main']},
            'toolset_sources': [str(DIRECTORY / 'table_access.json')]}))
        runtime = ToolsetRuntime(Gateway.from_file(config))
        def call(**args):
            return anyio.run(runtime.call, 'describe_data_table', {'table': 'SG_CON_SUBSTATION_B', **args}).structuredContent
        packet = call()
        fields = {c['name']: c for c in packet['data']['columns_digest']}
        assert len(fields) == 26
        assert fields['ID']['pk'] and fields['ID']['type'] == 'VARCHAR'
        assert fields['REGION']['ref'] == 'SG_DIC_REGION.CODE'
        assert len(json.dumps(packet, ensure_ascii=False, separators=(',', ':')).encode()) <= 2500
        details = call(columns=['REGION'])['data']['columns']
        assert [c['name'] for c in details] == ['REGION']
        assert details[0]['declared_links']
        assert len(call(include_column_details=True)['data']['columns']) == 26
