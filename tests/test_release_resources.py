from pathlib import Path
import tempfile
import unittest


class ReleaseResourceTests(unittest.TestCase):
    def test_missing_contract_resources_are_rejected(self):
        from data_gateway.release_check import check_resources
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, 'resource'):
                check_resources(Path(directory))

    def test_installed_contracts_are_validated(self):
        from data_gateway.release_check import check_resources
        report = check_resources()
        self.assertGreater(report['registrations'], 0)
        self.assertGreater(report['tools'], 0)

    def test_national_provider_contract_bundle_is_complete(self):
        from data_gateway.release_check import check_provider_resources
        from epri_national_dispatch_bus.contracts import contract_directory
        report=check_provider_resources(contract_directory())
        self.assertEqual(report['registrations'],6)
        self.assertEqual(report['tools'],26)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError,'national'):
                check_provider_resources(Path(folder))
