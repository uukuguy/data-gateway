import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from data_gateway.toolset_management import ToolsetManagement,digest

class GenerationCacheTests(unittest.TestCase):
    def test_repeated_reads_do_not_revalidate_unchanged_registrations(self):
        manager=object.__new__(ToolsetManagement)
        manager.runtime=SimpleNamespace();manager.policy={'tools':{}}
        manager.documents=Mock(return_value={'a':{'version':'1'}})
        expected=digest({'documents':manager.documents.return_value,'policy':manager.policy})
        self.assertEqual(manager.generation,expected)
        self.assertEqual(manager.generation,expected)
        self.assertEqual(manager.documents.call_count,1)
        manager.policy={'tools':{'x':False}}
        self.assertNotEqual(manager.generation,expected)
        manager.documents.return_value={'a':{'version':'2'}}
        manager.runtime=SimpleNamespace()
        self.assertEqual(manager.generation,digest({'documents':manager.documents.return_value,'policy':manager.policy}))
        self.assertEqual(manager.documents.call_count,3)
