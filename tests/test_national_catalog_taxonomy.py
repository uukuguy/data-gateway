import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.catalog_taxonomy import group_types
class TaxonomyTests(unittest.TestCase):
 def test_preserves_source_category_and_object_code(self):
  g=group_types([{'CODE':'0101','NAME_CHN':'电网','NAME_ENG':'PWRGRID','CATEGORY':'CON'},{'CODE':'9004','NAME_CHN':'气象站点','NAME_ENG':'WEATHERSTATION','CATEGORY':'COM'}],{'0101':52,'9004':18},True)
  self.assertEqual({x['category'] for x in g},{'CON','COM'});self.assertEqual(next(x for x in g if x['category']=='CON')['types'][0]['table_count'],52)
 def test_unknown_counts_are_not_zero_and_unknown_categories_survive(self):
  g=group_types([{'CODE':'x','NAME_CHN':'新类型','CATEGORY':'NEW'}],{},False);self.assertEqual(g[0]['category'],'NEW');self.assertIsNone(g[0]['types'][0]['table_count'])
 def test_complete_counts_allow_actual_zero(self):
  g=group_types([{'CODE':'x','NAME_CHN':'空类型','CATEGORY':'NEW'}],{},True);self.assertEqual(g[0]['types'][0]['table_count'],0)
