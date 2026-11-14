"""Instance data-maintenance dispatch, independent of HTTP and publication locks."""
import asyncio


class DataMaintenanceService:
    def __init__(self, gateway, source_access_allowed, *, aggregate_factory=None):
        self.gateway = gateway
        self.source_access_allowed = source_access_allowed
        self.aggregate_factory = aggregate_factory
        self._provider_locks = {}

    async def provider_data(self, payload):
        if set(payload) - {'action', 'provider_id', 'operation', 'arguments'}:
            raise ValueError('Unknown provider data management field')
        provider = payload.get('provider_id')
        if not isinstance(provider, str) or not provider:
            raise ValueError('Provider identity is required')
        arguments = payload.get('arguments', {})
        if not isinstance(arguments, dict):
            raise ValueError('Provider maintenance arguments must be an object')
        resource = getattr(self.gateway, '_resources', {}).get(provider)
        if resource is None or not callable(getattr(resource, 'manage_data', None)):
            raise ValueError('Provider has no data maintenance interface')
        lock = self._provider_locks.setdefault(provider, asyncio.Lock())
        async with lock:
            work = asyncio.create_task(asyncio.to_thread(resource.manage_data, payload.get('operation'), arguments,
                source_access_allowed=lambda: self.source_access_allowed(provider)))
            try:
                body = await asyncio.shield(work)
            except asyncio.CancelledError:
                # Cancelling the HTTP waiter cannot stop its thread. Keep ownership
                # until the worker exits, including repeated cancellation requests.
                while not work.done():
                    try:
                        await asyncio.shield(work)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not work.cancelled():
                    work.exception()  # Retrieve worker failures; caller still sees cancellation.
                raise
        if isinstance(body, dict):
            body = {**body, 'provider_enabled': self.source_access_allowed(provider)}
        return body

    async def aggregate(self, payload):
        if payload.get('action') not in {'aggregate_status', 'aggregate_check', 'aggregate_rebuild'}:
            raise ValueError('Unknown aggregate maintenance action')
        factory = self.aggregate_factory
        if factory is None:
            from .aggregate_management import controller
            factory = controller
        # Construction and start can inspect databases; neither belongs on the event loop.
        def dispatch():
            manager = factory(self.gateway)
            if payload['action'] == 'aggregate_status':
                return manager.status(), 200
            return manager.start(force=payload['action'] == 'aggregate_rebuild',
                                 table_ref=payload.get('table_ref')), 202
        return await asyncio.to_thread(dispatch)
