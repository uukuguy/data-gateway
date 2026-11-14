"""The gateway compatibility paths must resolve to provider-owned implementations."""
import importlib.util
import unittest

class PluginLayoutTests(unittest.TestCase):
    def test_provider_package_is_available(self):
        self.assertIsNotNone(importlib.util.find_spec('epri_service_bus'), 'Bus implementation must live in providers/epri-service-bus')

    def test_gateway_methods_are_provider_owned(self):
        from epri_service_bus import implementation
        self.assertEqual(implementation.query_measurement_history.__module__, 'epri_service_bus.implementation')
        self.assertEqual(implementation.discover_measurement_services.__module__, 'epri_service_bus.implementation')

    def test_legacy_transport_and_request_imports_keep_identity(self):
        self.assertIsNotNone(importlib.util.find_spec('epri_service_bus'))
        from epri_service_bus.measurement import SourceError, DubboDiagnosticTransport
        from epri_service_bus.measurement_api import MeasurementRequest
        from data_gateway import measurement, measurement_api
        self.assertIs(measurement.SourceError, SourceError)
        self.assertIs(measurement.DubboDiagnosticTransport, DubboDiagnosticTransport)
        self.assertIs(measurement_api.MeasurementRequest, MeasurementRequest)

    def test_workbench_revision_includes_provider_code(self):
        self.assertIsNotNone(importlib.util.find_spec('data_gateway.source_revision'))
        from data_gateway.source_revision import source_revision
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);gateway=root/'gateway';provider=root/'provider'
            gateway.mkdir();provider.mkdir()
            (gateway/'main.py').write_text('gateway')
            (provider/'logic.py').write_text('provider-v1')
            roots={'data_gateway':gateway,'epri_service_bus':provider}
            before=source_revision(roots)
            (provider/'logic.py').write_text('provider-v2')
            self.assertNotEqual(source_revision(roots),before)
            before=source_revision(roots)
            (provider/'__pycache__').mkdir()
            (provider/'__pycache__/logic.pyc').write_bytes(b'cache')
            self.assertEqual(source_revision(roots),before)
