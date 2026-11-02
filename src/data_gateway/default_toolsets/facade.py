"""Provider library compatibility façade, initialized only when its tools load."""
def provider_context(context):
    from ..service import Gateway
    if isinstance(context,Gateway):return context
    facade=getattr(context,'_grid_facade',None)
    if facade is None:
        # Registration publication does not reset data caches or active model jobs.
        facade=context.resource('grid-default',lambda:Gateway(context.catalog,data_sources=context.data_sources)) if hasattr(context,'resource') else Gateway(context.catalog,data_sources=context.data_sources)
        context._grid_facade=facade
    return facade
