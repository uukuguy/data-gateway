"""Data operations owned by this toolset."""



class Operations:
    def find_transfer_routes(self, route_type, name=None, route_id=None, limit=20, offset=0):
        return self._business_records('plans', 'find', route_type=route_type, name=name, route_id=route_id, limit=limit, offset=offset)


    def get_transfer_route_paths(self, route_ref, limit=10, offset=0, path_id=None):
        return self._business_records('plans', 'paths', route_ref=route_ref, limit=limit, offset=offset, path_id=path_id)


    def get_section_definition(self, object_ref):
        return self._resource_service('section', object_ref=object_ref)

