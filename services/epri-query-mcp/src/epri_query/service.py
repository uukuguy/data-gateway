from typing import Annotated

from pydantic import Field

from .common import BaseService, ExpectedEnvironment, ExpectedRevision, ExpectedService, ExpectedSource, Result, operation
from .database.exploration import Exploration
from .database.foreign_keys import outgoing
from .database.column_search import normalized_terms
from .database.field_candidates import column_comments, field_candidates, field_context
from .errors import SourceError
from .query_types import QueryRequest, query_dict

MetadataTerm = Annotated[str, Field(min_length=1, max_length=64)]
MetadataTerms = Annotated[list[MetadataTerm], Field(min_length=1, max_length=5)]
ColumnName = Annotated[str, Field(min_length=1, max_length=128)]
RequiredColumns = Annotated[list[ColumnName], Field(min_length=1, max_length=8)]


class QueryService(BaseService):
    service_name='电科院结构化查询 MCP'
    tools=('describe_service','search_data_catalog','describe_data_table','prepare_data_query','execute_data_query')

    def __init__(self, config):
        super().__init__(config)
        self.exploration = Exploration(self.backend, service_instance=self.settings.instance_id,
                                       data_environment=self.settings.data_environment)

    @operation
    def search_data_catalog(self, query: str='', limit: int=50, offset: int=0, refresh: bool=False, *, exact_table: bool=False, required_columns: RequiredColumns | None=None,
            metadata_terms: MetadataTerms | None=None, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """List authorized physical tables. For a known full table_ref, set exact_table=true with query=schema.table for case-sensitive equality before pagination. Otherwise query is a case-insensitive substring. Use metadata_terms for 1..5 case-insensitive literal keywords from the question. Every term must match table or column names or Dameng comments. metadata_matches gives one clue per zero-based term_index, never verified business meaning. Optional required_columns matches all 1..8 exact case-sensitive column names before pagination, without reading records. Combine with a table substring in query to narrow metadata work. Confirm meaning with describe_data_table; estimated counts are not current exact counts. Use full table_ref."""
        return self.backend.list_tables(query=query,limit=limit,offset=offset,refresh=refresh,exact_table=exact_table,required_columns=required_columns,metadata_terms=metadata_terms)

    @operation
    def describe_data_table(self, table: str, *, include_foreign_keys: bool=False,
            numeric_terms: MetadataTerms | None=None, calendar_terms: MetadataTerms | None=None,
            expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Describe columns, primary key and indexes. field_candidates summarizes declared numeric and calendar (DATE/DATETIME/TIMESTAMP) columns. Only unique has a column name. Review multiple, primary_key or incomplete_types against the schema. To narrow multiple candidates, pass numeric_terms or calendar_terms (1..5 literal keywords per role). In field_matches all terms for a role must match the same column name or Dameng column comment, ignoring case. matched_on follows input order. Copy field_context_sha256 to request.expected_field_context_sha256 when using these base table clues. Confirm meaning and units before planning. include_foreign_keys requests visible outgoing references to authorized primary keys. Use all ordered pairs and foreign_key_direction on joins. Empty or unavailable metadata never proves no relationship."""
        terms = {
            role: normalized_terms(values)
            for role, values in (("numeric", numeric_terms), ("calendar", calendar_terms))
            if values is not None
        }
        # A stable Dameng connection does not identify a schema revision.
        # Rediscovery after a rejected plan must see the current definition.
        unversioned = self.backend.driver.name == "dameng"
        if unversioned:
            self.backend.refresh_query_tables([table])
        if not unversioned and not include_foreign_keys:
            data = self.backend.describe_table(table)
        else:
            source = self.backend.require_physical_table(table)
            data = self.backend.describe_table(source.key, refresh=True)
        if unversioned and not data["columns"]:
            raise SourceError("schema_unavailable", "No visible column definitions. Rediscover the table.",
                              path="/table", executed=False)
        data["field_candidates"] = field_candidates(data)
        if terms:
            comments = column_comments(self.backend.driver, data)
            data["field_matches"] = field_candidates(data, terms=terms, comments=comments)
            data["field_context_sha256"] = field_context(data, comments)
        if not include_foreign_keys:
            return data
        data.pop("source_schema", None)
        keys = outgoing(self.backend, source, {c["name"] for c in data["columns"]})
        return dict(data, foreign_keys=keys or [], foreign_key_scope=(
            "visible_outgoing_primary_keys" if keys is not None else "unavailable"
        ), referential_integrity_verified=False)

    @operation
    def prepare_data_query(self, request: QueryRequest, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Preflight without executing the data query. Compare request_sha256 to the normalized request and each tables[].schema_sha256 to [columns,primary_key] from describe_data_table (sorted compact ASCII JSON, SHA-256). Discard changed plans. request={table,columns:['t.ID'],filters:[{field:'t.ID',op:'eq',value:'id'}],joins:[{table,alias:'r',left:'t.ID',right:'r.ID',kind:'inner'|'left'}],group_by:[],aggregates:[{op:'count'|'count_distinct'|'sum'|'avg'|'min'|'max',field:'t.ID' or count '*',as:'n'}],limit:100}. Base alias t; <=2 joins/30 filters/40 outputs/1000 rows. Filters eq/ne/gt/gte/lt/lte/range (inclusive start, exclusive end) and in (nonempty list of non-null scalars, <=100 total across in filters). Aggregate columns must equal group_by. No SQL/order_by. Output limits do not bound scans. Joins may multiply rows; units and additivity need verification."""
        return self.exploration.prepare(query_dict(request), expected_source_revision)

    @operation
    def execute_data_query(self, request: QueryRequest, expected_query_ref: str | None=None, *, expected_data_environment: ExpectedEnvironment=None,
            expected_source_sha256: ExpectedSource=None, expected_service_sha256: ExpectedService=None,
            expected_source_revision: ExpectedRevision=None) -> Result:
        """Execute the same request as prepare_data_query; Pass expected_query_ref from preflight to reject a change in request, source, service instance or environment. Prepare again on change. Read-only, bound values, <=1000 rows/2 MB. truncated/whole_result_returned describe result completeness, not business completeness. No raw SQL or automatic cache. Timeout is terminal for this attempt: narrow indexed predicates/time window instead of retrying unchanged."""
        protected = any(
            (request.get(key) if isinstance(request, dict) else getattr(request, key, None)) is not None
            for key in ("join_coverage_check", "expected_field_context_sha256")
        )
        if (self.settings.require_query_ref or protected) and not (isinstance(expected_query_ref, str) and expected_query_ref.strip()):
            raise SourceError('query_ref_required', 'Prepare this request and supply its query_ref.',
                              path='/expected_query_ref', executed=False, source_accessed=False,
                              next_action='prepare_again')
        return self.exploration.query(query_dict(request), expected_query_ref, expected_source_revision)
