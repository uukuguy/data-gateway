"""Provider-owned table operations shared by local functions, HTTP and MCP."""
from pathlib import Path
import json
from pydantic import validate_call
from data_gateway.contracts import DatabaseConfig, Result
from data_gateway.database.factory import create_backend
from data_gateway.database.source_access import DatabaseSourceAccess

class TableOperations:
    def __init__(self,backend):self.backend,self.access=backend,DatabaseSourceAccess(backend)

    @classmethod
    def from_file(cls,path):
        path=Path(path).resolve();config=json.loads(path.read_text())
        return cls(create_backend(DatabaseConfig.model_validate(config['database']),path.parent))

    @validate_call
    def catalog_list_tables(self,query:str='',limit:int=50,offset:int=0)->Result:
        """列出可见表；保留准确表引用，不证明记录覆盖完整。"""
        return self.access.response('table_catalog',self.backend.list_tables,query=query,limit=limit,offset=offset)

    @validate_call
    def catalog_describe_table(self,table:str)->Result:
        """读取实际字段、原始类型及主键，不推断业务含义和单位。"""
        return self.access.response('table_definition',self.backend.describe_table,table=table)

    @validate_call
    def catalog_read_rows(self,table:str,columns:list[str]|None=None,filters:dict[str,str|int|float|None]|None=None,limit:int=20,offset:int=0)->Result:
        """参数绑定的等值过滤和分页查询；不接收SQL。"""
        return self.access.response('table_records',self.backend.query_records,table=table,columns=columns,filters=filters,limit=limit,offset=offset)
