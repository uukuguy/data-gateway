import copy
import json
from pathlib import Path
import unittest
from data_gateway.model_selection import evaluate, load_rules

class ModelSelectionTests(unittest.TestCase):
    def setUp(self):self.rules=load_rules(Path(__file__).resolve().parents[1]/'config/business/model-selection.json')
    def test_profile_thresholds_are_distinct(self):
        row={'VOLTAGE_TYPE':1005}
        self.assertEqual(evaluate(self.rules,'national','line',row)['decision'],'defer')
        self.assertEqual(evaluate(self.rules,'provincial','line',row)['decision'],'include_candidate')
    def test_missing_dc_and_unmapped_codes_are_not_guessed(self):
        for row in [{},{'VOLTAGE_TYPE':2002},{'VOLTAGE_TYPE':9999}]:
            self.assertEqual(evaluate(self.rules,'national','line',row)['decision'],'review')
    def test_confirmed_dependency_retained_but_unknown_value_stays_visible(self):
        result=evaluate(self.rules,'national','line',{},confirmed_dependency=True)
        self.assertEqual(result['decision'],'include_candidate');self.assertIn('voltage_unverified',result['gaps'])
    def test_unknown_bits_do_not_mean_interregional_line(self):
        result=evaluate(self.rules,'national','line',{'VOLTAGE_TYPE':1006,'STRIDE_FEATURE_TAG':'00001000'})
        self.assertEqual(result['decision'],'defer')
    def test_unsupported_devices_and_edited_profile(self):
        self.assertEqual(evaluate(self.rules,'national','generator',{})['decision'],'review')
        changed=copy.deepcopy(self.rules);changed['profiles']['national']['min_ac_kv']=220
        self.assertEqual(evaluate(changed,'national','line',{'VOLTAGE_TYPE':1005})['decision'],'include_candidate')
