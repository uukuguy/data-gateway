"""Data operations owned by this toolset."""



class Operations:
    def summarize_region_resources(self, scope, **arguments):
        return self._resource_service('summary',scope=scope, **arguments)


    def discover_power_resource_types(self):
        return self._resource_service('discover')


    def list_power_resources(self, resource_type, limit=20, offset=0, scope=None, expected_scope_ref=None):
        return self._resource_service('list', resource_type=resource_type, limit=limit, offset=offset,
            scope=scope, expected_scope_ref=expected_scope_ref)


    def get_power_resource(self, object_ref):
        return self._resource_service('get', object_ref=object_ref)

