import subprocess
import unittest
from pathlib import Path

class CatalogSessionStateTests(unittest.TestCase):
    def test_selection_filters_page_and_scroll_restore(self):
        root=Path(__file__).resolve().parents[1]
        subprocess.run(['node',str(root/'tests/bus_catalog_session_state.cjs')],cwd=root,check=True,capture_output=True,text=True)
