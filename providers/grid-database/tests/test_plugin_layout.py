"""Provider ownership and compatibility of persisted Python bindings."""
import importlib.util
import unittest

class DatabasePluginTests(unittest.TestCase):
    def test_database_provider_owns_backend_and_drivers(self):
        from data_gateway.database.backend import DatabaseBackend
        from data_gateway.database.drivers import SQLiteDriver, DamengDriver
        self.assertEqual(DatabaseBackend.__module__,'grid_database.database.backend')
        self.assertEqual(SQLiteDriver.__module__,'grid_database.database.drivers')
        self.assertEqual(DamengDriver.__module__,'grid_database.database.drivers')

    def test_database_tools_belong_to_provider(self):
        from data_gateway.service import Gateway
        for name,group in [('query_distribution_events','events'),('query_object_series','operation'),('query_source_records','table_access')]:
            self.assertEqual(getattr(Gateway,name).__module__,f'grid_database.toolsets.{group}.operations')

    def test_old_module_patch_reaches_same_implementation(self):
        self.assertIsNotNone(importlib.util.find_spec('grid_database'))
        from data_gateway.database import aggregate_cache as legacy
        from grid_database.database import aggregate_cache as plugin
        from unittest.mock import patch
        self.assertIs(legacy,plugin)
        with patch('data_gateway.database.aggregate_cache._dameng_marker',return_value='changed'):
            self.assertEqual(plugin._dameng_marker(None,None,None),'changed')

    def test_shared_error_is_owned_by_gateway(self):
        from data_gateway.measurement import SourceError
        self.assertEqual(SourceError.__module__,'data_gateway.source_errors')
        from epri_service_bus.measurement import SourceError as BusError
        self.assertIs(SourceError,BusError)

    def test_directory_helpers_belong_to_database_provider(self):
        from data_gateway.business import BusinessObjects
        from data_gateway.semantic_catalog import SemanticCatalog
        from data_gateway.region_members import RegionMembers
        from data_gateway.regions import resolve_region_scope
        self.assertEqual(BusinessObjects.__module__,'grid_database.domain.business')
        self.assertEqual(SemanticCatalog.__module__,'grid_database.domain.semantic_catalog')
        self.assertEqual(RegionMembers.__module__,'grid_database.domain.region_members')
        self.assertEqual(resolve_region_scope.__module__,'grid_database.domain.regions')

    def test_remaining_database_adapters_are_provider_owned(self):
        from data_gateway.network_model_source import ModelSource
        from data_gateway.time_defaults import resolve_time_arguments
        from grid_database.registration import register_database_provider
        self.assertEqual(ModelSource.__module__, 'grid_database.domain.network_model_source')
        self.assertEqual(resolve_time_arguments.__module__, 'grid_database.domain.time_defaults')
        self.assertEqual(register_database_provider.__module__, 'grid_database.registration')
