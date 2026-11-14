import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.relocate_integration_registrations import relocate


class RegistrationRelocationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = []
        for release in ('old', 'new'):
            path = root/release/'data_gateway/assets/toolsets/defaults/test.json'
            path.parent.mkdir(parents=True)
            path.write_text('{"version":1}')
            self.paths.append(path)
        self.old = json.dumps({'toolset_sources':[str(self.paths[0])], 'database':{'source_id':'same'}})
        self.new = json.dumps({'toolset_sources':[str(self.paths[1])], 'database':{'source_id':'same'}})
        self.active = {'base':hashlib.sha256(self.old.encode()).hexdigest(),
                       'entries':[{'path':'unchanged', 'revision':'kept'}],
                       'policy':{'providers':{'bus':False}}}

    def test_relocation_preserves_all_registration_and_policy_fields(self):
        result = relocate(self.active, self.old, self.new)
        self.assertNotEqual(result['base'], self.active['base'])
        self.assertEqual(result['entries'], self.active['entries'])
        self.assertEqual(result['policy'], self.active['policy'])
        self.assertEqual(self.active['base'], hashlib.sha256(self.old.encode()).hexdigest())

    def test_rejects_business_configuration_change(self):
        with self.assertRaisesRegex(ValueError, 'Configuration changed'):
            relocate(self.active, self.old, self.new.replace('same','different'))

    def test_rejects_changed_contract_and_wrong_saved_base(self):
        self.paths[1].write_text('{"version":2}')
        with self.assertRaisesRegex(ValueError, 'content changed'):
            relocate(self.active, self.old, self.new)
        with self.assertRaisesRegex(ValueError, 'old configuration'):
            relocate({**self.active,'base':'wrong'}, self.old, self.new)
