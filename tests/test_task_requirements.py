from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


class TaskRequirementsTests(unittest.TestCase):
    def test_merge_keeps_defaults_replaces_lists_and_snapshot_does_not_mutate_preset(self):
        from data_gateway.task_requirements import resolve_requirements
        preset = {'analysis': {'audience': '业务人员', 'focus': ['负荷', '电量']}, 'delivery': {'format': 'html'}}
        result = resolve_requirements(preset, {'analysis': {'focus': ['负荷']}}, ['delivery.format="markdown"'])
        self.assertEqual(result.delivery.format, 'markdown')
        self.assertEqual(result.analysis.audience, '业务人员')
        self.assertEqual(result.analysis.focus, ['负荷'])
        self.assertEqual(preset['analysis']['focus'], ['负荷', '电量'])
        self.assertFalse(result.data.allow_synthetic)

    def test_save_and_export_are_explicit_files_not_installed_skills(self):
        from data_gateway.task_requirements import resolve_requirements, export_requirements
        result = resolve_requirements({'delivery': {'required_sections': ['结论', '缺口']}}, {}, [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export_requirements(result, root / 'prompt.md', 'prompt')
            export_requirements(result, root / 'SKILL.md', 'skill')
            self.assertIn('结论', (root / 'prompt.md').read_text())
            self.assertIn('name:', (root / 'SKILL.md').read_text())
            self.assertIn('草稿', (root / 'SKILL.md').read_text())


class CharacterLimitTests(unittest.TestCase):
    def test_explicit_limit_checks_expanded_document(self):
        from data_gateway.task_requirements import resolve_requirements
        from data_gateway.agent_documents import Document, EvidenceStore, render_document
        import tempfile
        store=EvidenceStore(True)
        store.add('find_operation_data', {}, {'status':'ok','data':[]})
        doc=Document(title='测试',summary='字'*101,sections=[{'heading':'结论','body':'内容'},{'heading':'依据与局限','body':'缺口'}],citations=['e0001'])
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, '100'):
                render_document(doc, store, resolve_requirements({'delivery':{'max_chars':100}}), Path(directory))
