"""Data operations owned by this toolset."""
from data_gateway.contracts import gap, result



class Operations:
    def prepare_readonly_sql(self, sql, tables, parameters=None, max_rows=200):
        return self._readonly_sql('prepare',sql=sql,tables=tables,parameters=parameters,max_rows=max_rows)


    def execute_readonly_sql(self, sql, tables, parameters=None, max_rows=200, expected_query_ref=None):
        return self._readonly_sql('query',sql=sql,tables=tables,parameters=parameters,max_rows=max_rows,
            expected_query_ref=expected_query_ref)


    def _readonly_sql(self, operation, **arguments):
        from grid_database.database.readonly_sql import ReadonlySQL
        from grid_database.database.source_access import DatabaseSourceAccess
        from data_gateway.source_errors import SourceError
        try:
            backend = self.database
        except SourceError as error:
            if error.reason != 'binding_unavailable':
                raise
            return result('unavailable', gaps=[gap(error.reason, str(error))])
        if backend is None:
            return result('unavailable',gaps=[gap('source_not_connected','SQL data access is not configured')])
        response=DatabaseSourceAccess(backend).response('readonly_sql_'+operation,
            getattr(ReadonlySQL(backend),operation),**arguments)
        if response['status']=='ok' and response['data'].get('truncated'):
            response['status']='partial'
            response['gaps']=[gap('sql_result_truncated','Only a bounded prefix of the submitted SQL result was returned; inspect truncation_reasons')]
        return response

