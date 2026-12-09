import threading
import unittest
from assistant_app.conversation_cache import ConversationCache


class ConversationCacheTests(unittest.TestCase):
    def task(self, profile='corp:me', target='peer'):
        return dict(source='live',profile=profile,kind='private',target=target)

    def test_warm_is_nonblocking_and_click_reuses_inflight_lookup(self):
        started=threading.Event();release=threading.Event();calls=[]
        def read(task):
            calls.append(task);started.set();release.wait(2);return {'url':'link','title':'name'}
        cache=ConversationCache(read)
        try:
            cache.warm(self.task());self.assertTrue(started.wait(1))
            cache.warm(self.task());release.set()
            self.assertEqual(cache.get(self.task())['url'],'link')
            self.assertEqual(cache.get(self.task())['url'],'link')
            self.assertEqual(len(calls),1)
        finally:cache.close()

    def test_account_isolation_and_fresh_adoption(self):
        calls=[]
        def read(task):calls.append(task);return {'url':str(len(calls))}
        cache=ConversationCache(read)
        try:
            self.assertEqual(cache.get(self.task())['url'],'1')
            self.assertEqual(cache.get(self.task('other:me'))['url'],'2')
            self.assertEqual(cache.get(self.task(),fresh=True)['url'],'3')
            self.assertEqual(cache.get(self.task())['url'],'3')
            cache.clear()
            self.assertEqual(cache.get(self.task())['url'],'4')
        finally:cache.close()

    def test_failure_is_not_cached_and_sample_is_not_warmed(self):
        calls=[]
        def read(task):
            calls.append(task)
            if len(calls)==1:raise ValueError('lookup failed')
            return {'url':'ok'}
        cache=ConversationCache(read)
        try:
            self.assertFalse(cache.warm(dict(self.task(),source='sample')))
            with self.assertRaises(ValueError):cache.get(self.task())
            self.assertEqual(cache.get(self.task())['url'],'ok')
        finally:cache.close()

    def test_receive_schedules_only_eligible_live_message(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from assistant_app.service import Service
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root));service.started=True
            message=dict(key='a',kind='private',target='peer',sender='同事',sender_id='peer',text='问题？',source='live')
            with patch.object(service.conversation_cache,'warm') as warm:
                service.receive(message,'corp:me','self')
                self.assertEqual(warm.call_count,1)
                service.receive(dict(message,key='ack',text='收到'),'corp:me','self')
                service.receive(dict(message,key='own',sender_id='self'),'corp:me','self')
                self.assertEqual(warm.call_count,1)
            service.conversation_cache.close()

    def test_persists_across_restart_and_updates_only_after_fresh_check(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'cache.json'
            first=ConversationCache(lambda t:{'url':'old','title':'旧名字'},path=path)
            first.get(self.task());first.close()
            calls=[]
            def read(t):calls.append(t);return {'url':'new','title':'新名字'}
            second=ConversationCache(read,path=path)
            try:
                self.assertEqual(second.get(self.task())['url'],'old')
                self.assertEqual(calls,[])
                self.assertEqual(second.get(self.task(),fresh=True)['url'],'new')
                self.assertEqual(second.get(self.task())['title'],'新名字')
                self.assertEqual(len(calls),1)
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
                second.clear()
            finally:second.close()
            third=ConversationCache(read,path=path)
            try:
                third.get(self.task());self.assertEqual(len(calls),2)
            finally:third.close()

    def test_clear_invalidates_inflight_lookup_and_does_not_restore_old_value(self):
        started=threading.Event();release=threading.Event();calls=[]
        def read(task):
            calls.append(task)
            if len(calls)==1:
                started.set();release.wait(2);return {'url':'old'}
            return {'url':'new'}
        cache=ConversationCache(read)
        try:
            cache.warm(self.task());self.assertTrue(started.wait(1))
            cache.clear();release.set()
            self.assertEqual(cache.get(self.task())['url'],'new')
        finally:cache.close()
