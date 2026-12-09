import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant_app.analysis import Analyzer, collect_evidence, snapshot
from assistant_app.config import validate_config


class KnowledgeTests(unittest.TestCase):
    def source(self, root, kind='knowledge', ident='kb'):
        return dict(id=ident, name=ident, path=str(root), description='产品手册', keywords=['退款'], kind=kind)

    def test_config_migrates_and_validates_kind(self):
        with tempfile.TemporaryDirectory() as root:
            old = self.source(root); old.pop('kind')
            self.assertEqual(validate_config({'projects': [old]})['projects'][0]['kind'], 'code')
            self.assertEqual(validate_config({'projects': [self.source(root)]})['projects'][0]['kind'], 'knowledge')
            with self.assertRaises(ValueError):
                validate_config({'projects': [self.source(root, 'remote')]})

    def test_documents_nested_and_no_git_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root); (root/'manual').mkdir()
            (root/'manual'/'refund.txt').write_text('退款规则：七天内申请。')
            (root/'faq.md').write_text('# 退款说明\n请提供订单号。')
            (root/'code.py').write_text('# 退款')
            (root/'binary.txt').write_bytes(b'\x00refund')
            (root/'link.txt').symlink_to(root/'faq.md')
            found = collect_evidence(root, ['退款', 'refund'], kind='knowledge')
            self.assertEqual({x['path'] for x in found}, {'manual/refund.txt', 'faq.md'})
            with patch('assistant_app.analysis.subprocess.run', side_effect=AssertionError('Git must not run')):
                before = snapshot(root, kind='knowledge')
                (root/'faq.md').write_text('# 退款说明\n规则变更。')
                after = snapshot(root, kind='knowledge')
            self.assertNotEqual(before, after)
            self.assertEqual(before['kind'], 'knowledge')

    def test_combined_sources_namespace_and_validate_evidence(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for name in ('code', 'kb'):
                (root/name).mkdir(); (root/name/'faq.md').write_text('退款规则')
            sources = [self.source(root/'code', 'code', 'code'), self.source(root/'kb')]
            class Model:
                def complete(self, prompt, schema):
                    if 'project_id' in schema['properties']:
                        return dict(intent='question', project_id='code', confidence=1,
                                    keywords=['退款'], related_source_ids=['kb', 'unknown', 'kb'])
                    self.data = json.loads(prompt.split('\n', 1)[1])
                    return dict(summary='规则', analysis='依据文档', reply='请提供订单号', uncertainties=[],
                                evidence=[dict(path='kb/faq.md', line=1, reason='说明'),
                                          dict(path='unknown/faq.md', line=1, reason='伪造')])
            model = Model()
            _, answer, snap = Analyzer(model).analyze(dict(project_id='code', text='退款规则？'), dict(projects=sources), [])
            self.assertEqual({x['path'] for x in snap['excerpts']}, {'code/faq.md', 'kb/faq.md'})
            self.assertEqual(len(answer['evidence']), 1)
            self.assertEqual(len(snap['sources']), 2)
            self.assertIn('knowledge', json.dumps(model.data))

    def test_knowledge_only_analysis_detects_edits_and_cites_document(self):
        with tempfile.TemporaryDirectory() as root:
            doc = Path(root)/'refund.txt'
            doc.write_text('退款规则：七天内申请。')
            class Model:
                def complete(self, prompt, schema):
                    if 'project_id' in schema['properties']:
                        return dict(intent='question', project_id='kb', confidence=1,
                                    keywords=['退款'], related_source_ids=[])
                    doc.write_text('退款规则：更新后需人工审核。')
                    return dict(summary='文档规则', analysis='七天内申请', reply='七天内可申请',
                                uncertainties=[], evidence=[dict(path='refund.txt', line=1, reason='规则')])
            with patch('assistant_app.analysis.subprocess.run', side_effect=AssertionError('Git must not run')):
                ident, answer, snap = Analyzer(Model()).analyze(
                    dict(project_id='', text='退款怎么办'), dict(projects=[self.source(root)]), [])
            self.assertEqual(ident, 'kb')
            self.assertEqual(answer['evidence'][0]['path'], 'refund.txt')
            self.assertTrue(any('发生变化' in text for text in answer['uncertainties']))
            self.assertEqual(snap['kind'], 'knowledge')
