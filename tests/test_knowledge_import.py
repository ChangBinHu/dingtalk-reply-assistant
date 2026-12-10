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

    def test_transient_retries_same_cursor_then_completes(self):
        from assistant_app.knowledge_import import HistoryReadError
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db');calls=[]
            def reader(*args):
                calls.append(args[-1])
                if len(calls)<3:raise HistoryReadError('network','网络暂时不可用',True)
                return dict(messages=[dict(key='1',target='c',text='接口规则：必须携带订单号查询退款结果。')],has_more=False,cursor='')
            imp=KnowledgeImport(kb,reader,retry_delays=(0,0),page_delay=0)
            imp.start('p','2020-01-01');imp.thread.join(3)
            self.assertEqual(calls,['0','0','0'])
            self.assertEqual(kb.job('p')['status'],'complete')
            self.assertEqual(kb.job('p')['scanned'],1)
            self.assertEqual(kb.stats('p')['count'],1)
            self.assertEqual(kb.job('p')['retry_attempt'],0)

    def test_permanent_error_stops_without_retry_and_exhaustion_keeps_cursor(self):
        from assistant_app.knowledge_import import HistoryReadError
        for retryable,expected in [(False,1),(True,3)]:
            with tempfile.TemporaryDirectory() as tmp:
                kb=ChatKnowledge(Path(tmp)/'kb.db');calls=[]
                def reader(*args):
                    calls.append(args[-1]);raise HistoryReadError('test','可展示错误',retryable)
                imp=KnowledgeImport(kb,reader,retry_delays=(0,0),page_delay=0)
                imp.start('p','2020-01-01');imp.thread.join(3)
                self.assertEqual(len(calls),expected)
                self.assertEqual(kb.job('p')['status'],'failed')
                self.assertEqual(kb.job('p')['cursor'],'0')

    def test_pause_interrupts_retry_wait_and_resume_deduplicates(self):
        import time
        from assistant_app.knowledge_import import HistoryReadError
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            def reader(*args):raise HistoryReadError('rate_limit','请求过于频繁',True,60)
            imp=KnowledgeImport(kb,reader,retry_delays=(2,),page_delay=0)
            imp.start('p','2020-01-01')
            for _ in range(100):
                if kb.job('p').get('retry_attempt'):break
                time.sleep(.01)
            job=kb.job('p')
            self.assertGreater(job['next_retry_at'],time.time()+50)
            imp.pause();imp.thread.join(1)
            self.assertFalse(imp.thread.is_alive())
            self.assertEqual(kb.job('p')['status'],'paused')
            self.assertEqual(kb.job('p')['cursor'],'0')
            imp.reader=lambda *args:dict(messages=[],has_more=False,cursor='')
            imp.start('p',resume=True);imp.thread.join(1)
            self.assertEqual(kb.job('p')['status'],'complete')

    def test_reader_error_categories_do_not_expose_cli_payload(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from assistant_app.knowledge_import import read_page,HistoryReadError
        for payload,category,retry in [
            ({'success':False,'error':{'code':'Unauthorized','message':'secret-token'}},'auth',False),
            ({'success':False,'error':{'code':'Forbidden'}},'permission',False),
            ({'success':False,'error':{'code':'InvalidArgument'}},'invalid_request',False),
            ({'success':False,'error':{'status':429,'headers':{'Retry-After':'20'}}},'rate_limit',True),
            ({'success':False,'error':{'status':503}},'server',True),
            ({'success':False,'error':{'code':'unknown','message':'secret-token'}},'unknown',True)]:
            with patch('assistant_app.knowledge_import.subprocess.run',return_value=SimpleNamespace(returncode=1,stdout=json.dumps(payload),stderr='secret-token')):
                with self.assertRaises(HistoryReadError) as caught:read_page('p','s','e','0')
                error=caught.exception
                self.assertEqual(error.category,category)
                self.assertEqual(error.retryable,retry)
                self.assertNotIn('secret-token',str(error))
                if category=='rate_limit':self.assertEqual(error.retry_after,20)

    def test_null_text_is_counted_and_valid_messages_survive(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from assistant_app.knowledge_import import read_page
        batch=dict(openConversationId='chat',singleChat=True,messages=[
            dict(messageId='empty',text=None,content=''),
            dict(messageId='good',text='接口规则：退款必须提供订单号。')])
        payload=dict(success=True,result=dict(conversationMessagesList=[batch],hasMore=True,nextCursor='next'))
        with patch('assistant_app.knowledge_import.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(payload))):
            page=read_page('p','s','e','0')
        self.assertEqual([m['key'] for m in page['messages']],['good'])
        self.assertEqual(page['skipped_no_text'],1)
        self.assertEqual(page['cursor'],'next')

    def test_missing_source_still_stops_import(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from assistant_app.knowledge_import import read_page
        payload=dict(success=True,result=dict(conversationMessagesList=[dict(messages=[dict(text=None)])],hasMore=False))
        with patch('assistant_app.knowledge_import.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(payload))):
            with self.assertRaises(ValueError):read_page('p','s','e','0')

    def test_page_with_only_unreadable_text_advances_with_separate_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db');calls=[]
            def reader(profile,start,end,cursor):
                calls.append(cursor)
                if cursor=='0':return dict(messages=[],skipped_no_text=2,has_more=True,cursor='next')
                return dict(messages=[dict(key='one',target='c',text='接口规则：退款必须提供订单号。')],has_more=False,cursor='')
            imp=KnowledgeImport(kb,reader,page_delay=0)
            imp.start('p','2020-01-01');imp.thread.join(3)
            job=kb.job('p')
            self.assertEqual(job['status'],'complete')
            self.assertEqual(calls,['0','next'])
            self.assertEqual(job['scanned'],3)
            self.assertEqual(job['skipped_no_text'],2)
            self.assertEqual(job['stored'],1)
