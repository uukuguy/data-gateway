"""Provider library compatibility façade, initialized only when its tools load."""
def provider_context(context):
    from ..service import Gateway
    from grid_database.context import DatabaseContext
    if isinstance(context,(Gateway,DatabaseContext)):return context
    facade=getattr(context,'_grid_facade',None)
    if facade is None:
        # Registration publication does not reset data caches or active model jobs.
        if hasattr(context,'resource'):
            facade=context.resource('grid-default',lambda:DatabaseContext.from_host(context))
        else:
            facade=Gateway(context.catalog,data_sources=getattr(context,'data_sources',None))
        context._grid_facade=facade
    return facade
