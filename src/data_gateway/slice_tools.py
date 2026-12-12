"""Compose the optional slice tools using one authorization and execution context."""
from .contracts import gap, result
from .derived_trial import SliceViews
from .slice_store import TemporarySlices
from .toolset_runtime import as_result
from .slice_bindings import bind_readers, source_revision_reader
from .slice_catalog import register_catalog
from .slice_dynamic_tools import register_dynamic_tools
from .slice_preparation import register_preparation
from .slice_reader import register_reader
from .slice_validation import register_validation


def register_slice_tools(mcp, *, gateway, state_dir, annotations, get_runtime, platform_response):
    slice_views = SliceViews(state_dir / "slice-views")
    invalid_views = state_dir / "slice-view-invalidations"

    receipt_store = TemporarySlices(state_dir / "slice-view-validation")
    page_store = TemporarySlices(state_dir / "slice-view-pages")
    draft_store = TemporarySlices(state_dir / "slice-view-drafts")

    def slice_access_error():
        return as_result(result("error", gaps=[gap("view_storage_unavailable", "此实例仅允许主访问凭据管理视图")]))

    slice_source_revision = source_revision_reader(gateway, get_runtime)
    services = dict(get_runtime=get_runtime, platform_response=platform_response)
    views = dict(slice_source_revision=slice_source_revision, slice_views=slice_views, invalid_views=invalid_views)
    dynamic_read = register_dynamic_tools(mcp, gateway=gateway, state_dir=state_dir, annotations=annotations,
                                          slice_source_revision=slice_source_revision, **services)
    guard, preview = register_preparation(mcp, annotations=annotations, draft_store=draft_store,
                                          slice_access_error=slice_access_error, **services)
    semantic_query, provincial_arguments, read_metric, read_provincial, read_page = bind_readers(
        gateway=gateway, get_runtime=get_runtime, page_store=page_store,
        slice_source_revision=slice_source_revision, dynamic_read=dynamic_read)
    register_catalog(mcp, annotations=annotations, slice_access_error=slice_access_error, **services, **views)
    readers = dict(semantic_query=semantic_query, provincial_arguments=provincial_arguments,
                   read_provincial_slice=read_provincial, preview_derived_source=preview)
    register_validation(mcp, receipt_store=receipt_store, slice_access_error=slice_access_error,
                        **services, **views, **readers)
    register_reader(mcp, annotations=annotations, page_store=page_store, guard_record_slice=guard,
                    read_metric_slice=read_metric, read_provincial_page=read_page, **services, **views, **readers)
