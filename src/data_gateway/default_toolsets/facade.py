"""Provider library compatibility façade, initialized only when its tools load."""
def provider_context(context):
    try:
        from data_gateway.bound_context import BoundDatasetContext
        if isinstance(context,BoundDatasetContext):return context
    except ImportError:
        pass
    try:
        from epri_service_bus.context import NativeBusContext
        if isinstance(context,NativeBusContext):return context
    except ImportError:
        pass
    from grid_database.context import DatabaseContext
    if isinstance(context,DatabaseContext):return context
    facade=getattr(context,'_grid_facade',None)
    if facade is None:
        # Registration publication does not reset data caches or active model jobs.
        facade=context.resource('grid-default',lambda:DatabaseContext.from_host(context)) if hasattr(context,'resource') else DatabaseContext.from_host(context)
        context._grid_facade=facade
    return facade
