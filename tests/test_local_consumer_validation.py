"""The acceptance check must reject plausible but inconsistent client products."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location('local_consumer_validation',
    Path(__file__).parents[1] / 'scripts/validate_capstone_local_architecture.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LocalConsumerValidationTests(unittest.TestCase):
    def setUp(self):
        self.series = {'data': {'unit': 'MW', 'points': [
            {'value': 0, 'valid': True}, {'value': 2, 'valid': True},
            {'value': None, 'valid': False}]}}
        self.statistics = {'data': {'count': 2, 'min': {'value': 0}, 'max': {'value': 2}, 'mean': 1},
                           'provenance': {'unit': 'MW'}}

    def test_zero_is_valid_and_missing_is_not_counted(self):
        self.assertEqual(len(module.assert_day_statistics(self.series, self.statistics)), 3)

    def test_rejects_numerical_and_unit_mismatch(self):
        for key, value in [('mean', 2), ('count', 3)]:
            with self.subTest(key=key):
                changed = deepcopy(self.statistics)
                changed['data'][key] = value
                with self.assertRaises(AssertionError):
                    module.assert_day_statistics(self.series, changed)
        self.statistics['provenance']['unit'] = 'kW'
        with self.assertRaises(AssertionError):
            module.assert_day_statistics(self.series, self.statistics)

    def test_rejects_remote_instance_before_loading_client(self):
        for url in ['https://127.0.0.1/mcp', 'http://192.0.2.1/mcp', 'http://example.com/mcp']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                module.loopback(url)
