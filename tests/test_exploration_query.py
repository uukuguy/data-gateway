import test_database_backend
import unittest
import sqlite3
from data_gateway.database.exploration import Exploration

class ExplorationTests(unittest.TestCase):
    def setUp(self):
        test_database_backend.DatabaseBackendTests.setUp(self); self.e=Exploration(self.backend)
        with sqlite3.connect(self.path) as c:
            c.executescript("CREATE TABLE LINKS (ID TEXT, KIND TEXT); INSERT INTO LINKS VALUES ('001','a'),('001','b'),('002','a');")
    def test_prepare_and_bound_filter(self):
        q={'table':'OBJECTS','columns':['t.ID'],'filters':[{'field':'t.NOTE','op':'eq','value':"x' OR 1=1 --"}]}
        p=self.e.prepare(q)
        self.assertEqual(self.e.query(q,expected_query_ref=p['query_ref'])['rows'],[{'t.ID':'003'}])
        with self.assertRaises(ValueError):self.e.query({**q,'limit':2},expected_query_ref=p['query_ref'])
    def test_join_count_and_truncation(self):
        q={'table':'OBJECTS','joins':[{'table':'LINKS','alias':'l','left':'t.ID','right':'l.ID','kind':'left'}],
           'group_by':['t.ID'],'aggregates':[{'op':'count','field':'l.KIND','as':'n'}],'limit':2}
        r=self.e.query(q)
        self.assertEqual(r['rows'],[{'t.ID':'001','n':2},{'t.ID':'002','n':1}]);self.assertTrue(r['truncated'])
        self.assertFalse(r['business_semantics_verified'])
    def test_invalid_field_operation_and_unverified_numeric(self):
        for q in [{'table':'OBJECTS','columns':['t.ID; DROP TABLE OBJECTS']},
                  {'table':'OBJECTS','aggregates':[{'op':'random','field':'t.ID','as':'n'}]},
                  {'table':'OBJECTS','aggregates':[{'op':'sum','field':'t.VALUE','as':'n'}]}]:
            with self.assertRaises(ValueError):self.e.prepare(q)
    def test_profile_and_relation_samples(self):
        p=self.e.profile('OBJECTS',['NOTE'],sample_rows=2)
        self.assertEqual(p['columns'][0]['null_count'],1);self.assertTrue(p['sample_truncated'])
        r=self.e.check_relation('OBJECTS','ID','LINKS','ID',sample_rows=3)
        self.assertEqual(r['multiple_match_keys'],1);self.assertEqual(r['unmatched_keys'],1)
        self.assertFalse(r['whole_table_verified'])
