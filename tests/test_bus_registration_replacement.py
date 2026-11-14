import copy
import json
from pathlib import Path
import tempfile
import unittest
from scripts.replace_bus_registrations import OLD, NEW, _digest, _hash, replace


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.old=root/'old/data_gateway/assets/toolsets/defaults';self.old.mkdir(parents=True)
        self.new=root/'new/data_gateway/assets/toolsets/defaults';self.new.mkdir(parents=True)
        self.saved=root/'saved';self.saved.mkdir()
        def document(identity, count=1, provider='epri-service-bus'):
            return {'registration_id':identity,'metadata':{'provider_id':provider},'tools':[{'name':identity+str(i)} for i in range(count)]}
        def write(folder, doc):
            p=folder/(doc['registration_id']+'.json');p.write_text(json.dumps(doc));return str(p)
        old_docs=[document(x) for x in sorted(OLD)]
        new_docs=[document(x, 19 if i == 0 else 1) for i,x in enumerate(sorted(NEW))]
        other=document('default.db',provider='database')
        self.oldsettings=json.dumps({'toolset_sources':[write(self.old,d) for d in old_docs+[other]],'credentials':'unchanged'})
        self.newsettings=json.dumps({'toolset_sources':[write(self.new,d) for d in new_docs+[other]],'credentials':'unchanged'})
        saved=old_docs+[document('custom.db',provider='database')]
        self.active={'base':_hash(self.oldsettings),'policy':{'providers':{'epri-service-bus':False}},'entries':[{'registration_id':d['registration_id'],'revision':_digest(d),'path':write(self.saved,d),'connections':{'x':{'test':'retained'}}} for d in saved]}
    def test_preserves_other_and_policy(self):
        original=copy.deepcopy(self.active); result=replace(self.active,self.oldsettings,self.newsettings)
        self.assertEqual(self.active,original)
        self.assertEqual(result['entries'],original['entries'][-1:]);self.assertEqual(result['policy'],original['policy'])
        self.assertEqual(result['base'],_hash(self.newsettings))
    def test_reject_settings_changes(self):
        new=json.loads(self.newsettings);new['credentials']='changed'
        with self.assertRaises(ValueError): replace(self.active,self.oldsettings,json.dumps(new))
    def test_reject_nonbus_change(self):
        (self.new/'default.db.json').write_text('{}')
        with self.assertRaises((ValueError, KeyError)): replace(self.active,self.oldsettings,self.newsettings)
    def test_reject_bad_revision(self):
        self.active['entries'][0]['revision']='bad'
        with self.assertRaises(ValueError): replace(self.active,self.oldsettings,self.newsettings)
    def test_reject_missing_or_unknown_bus(self):
        self.active['entries'].pop(0)
        with self.assertRaises(ValueError): replace(self.active,self.oldsettings,self.newsettings)
