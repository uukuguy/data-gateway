"""Tests for national-bus industry-default unit conventions (independent of SQLite)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/src'))

from epri_national_dispatch_bus.unit_conventions import (  # noqa: E402
    MEAS_TYPE_DEFAULT_UNITS,
    instance_unit_conventions,
    resolve_metric_unit,
    unit_convention_note,
)


class NationalUnitConventionTests(unittest.TestCase):
    def test_source_declared_takes_precedence(self):
        res = resolve_metric_unit(metric_id='51112001', declared_unit='kW')
        self.assertEqual(res['unit'], 'kW')
        self.assertEqual(res['declared'], 'kW')
        self.assertEqual(res['domain_default'], 'kW')
        self.assertEqual(res['basis'], 'source_declared')

    def test_meas_type_and_eight_digit_metric_id_resolution(self):
        cases = [
            ('51112001', None, 'MW'),
            ('16012001', None, 'MW'),
            ('51032001', None, 'MW'),
            ('00001001', None, 'Hz'),
            ('00002002', None, 'MVar'),
            ('00002003', None, 'MVA'),
            ('00002201', None, 'kV'),
            ('00002401', None, 'kA'),
            ('13802135', None, '元/MWh'),
            ('00006016', None, '%'),
            ('51066020', None, '个'),
            ('14016023', None, '1'),
        ]
        for metric_id, meas_type, expected in cases:
            res = resolve_metric_unit(metric_id=metric_id, meas_type=meas_type)
            self.assertEqual(res['unit'], expected, metric_id)
            self.assertIsNone(res['declared'])
            self.assertEqual(res['basis'], 'grid_industry_default')
            note = unit_convention_note(res)
            self.assertEqual(note['domain_default'], expected)
            self.assertEqual(note['basis'], 'grid_industry_default')

    def test_chinese_keyword_resolution_when_code_not_in_table(self):
        res = resolve_metric_unit(metric_id='99999999', name='省网调峰电量', descr='电量(MWh)')
        self.assertEqual(res['unit'], 'MWh')
        self.assertEqual(res['basis'], 'grid_industry_default')

        res_volt = resolve_metric_unit(metric_id='99999998', name='母线相电压')
        self.assertEqual(res_volt['unit'], 'kV')

        res_unknown_code = resolve_metric_unit(metric_id='custom-metric', name='未知名称')
        self.assertEqual(res_unknown_code['unit'], 'MW')
        self.assertEqual(res_unknown_code['basis'], 'grid_industry_default')

    def test_instance_unit_conventions_cover_core_domains(self):
        items = instance_unit_conventions()
        domains = {item['domain']: item['default_unit'] for item in items}
        self.assertEqual(domains['active_power'], 'MW')
        self.assertEqual(domains['voltage'], 'kV')
        self.assertEqual(domains['frequency'], 'Hz')
        self.assertGreaterEqual(len(MEAS_TYPE_DEFAULT_UNITS), 100)


if __name__ == '__main__':
    unittest.main()
