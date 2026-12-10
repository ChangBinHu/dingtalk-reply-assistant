import tempfile
import unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge
from assistant_app.knowledge_import import KnowledgeImport

class ImportTests(unittest.TestCase):
    def test_paging_and_failure_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db');calls=[]
            def reader(profile,start,end,cursor):
                calls.append(cursor)
                if cursor=='0':return {'messages':[dict(key='one',target='c',text='接口规则：必须携带订单号查询退款结果。')],'has_more':True,'cursor':'next'}
                raise ValueError('query failed')
            importer=KnowledgeImport(kb,reader)
            importer.start('p','2020-01-01');importer.thread.join(3)
            self.assertEqual(kb.job('p')['status'],'failed');self.assertEqual(kb.job('p')['cursor'],'next')
            importer.reader=lambda *args:dict(messages=[],has_more=False,cursor='')
            importer.start('p',resume=True);importer.thread.join(3)
            self.assertEqual(kb.job('p')['status'],'complete');self.assertEqual(kb.stats('p')['count'],1)
    def test_stalled_cursor_is_not_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            imp=KnowledgeImport(kb,lambda *args:dict(messages=[],has_more=True,cursor='0'))
            imp.start('p','2020-01-01');imp.thread.join(3)
            self.assertEqual(kb.job('p')['status'],'failed')

    def test_null_cursor_is_rejected(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import json
        from assistant_app.knowledge_import import read_page
        payload=dict(success=True,result=dict(conversationMessagesList=[],hasMore=True,nextCursor=None))
        with patch('assistant_app.knowledge_import.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(payload))):
            with self.assertRaises(ValueError):read_page('p','start','end','0')

    def test_cancel_does_not_advance_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            def reader(*args):
                imp.pause()
                return dict(messages=[dict(key='1',target='c',text='接口规则：必须携带订单号查询退款结果。')],has_more=True,cursor='next')
            imp=KnowledgeImport(kb,reader)
            imp.start('p','2020-01-01');imp.thread.join(3)
            self.assertEqual(kb.job('p')['status'],'paused')
            self.assertEqual(kb.job('p')['cursor'],'0')
            self.assertEqual(kb.stats('p')['count'],0)

    def test_empty_page_with_advancing_cursor_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            def reader(profile,start,end,cursor):
                if cursor=='0':return dict(messages=[],has_more=True,cursor='next')
                return dict(messages=[dict(key='1',target='c',text='接口规则：必须携带订单号查询退款结果。')],has_more=False,cursor='')
            imp=KnowledgeImport(kb,reader)
            imp.start('p','2020-01-01');imp.thread.join(3)
            self.assertEqual(kb.job('p')['status'],'complete')
            self.assertEqual(kb.job('p')['pages'],2)
            self.assertEqual(kb.stats('p')['count'],1)
