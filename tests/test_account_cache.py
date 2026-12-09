import threading
import unittest
from assistant_app.account_cache import AccountCache


class AccountCacheTests(unittest.TestCase):
    def test_display_reuses_cache_without_background_queries(self):
        calls=[]
        def read(profile):
            calls.append(profile);return {'user_id':'me','corp_id':profile}
        cache=AccountCache(read)
        for _ in range(100):
            self.assertEqual(cache.get('a')['user_id'],'me')
        self.assertEqual(calls,['a'])

    def test_fresh_check_updates_account_and_profiles_are_isolated(self):
        calls=[]
        def read(profile):
            calls.append(profile);return {'user_id':str(len(calls)),'corp_id':profile}
        cache=AccountCache(read)
        self.assertEqual(cache.get('a')['user_id'],'1')
        self.assertEqual(cache.get('b')['user_id'],'2')
        self.assertEqual(cache.get('a',fresh=True)['user_id'],'3')
        self.assertEqual(cache.get('a')['user_id'],'3')
        self.assertEqual(cache.get('b')['user_id'],'2')
        cache.clear()
        self.assertEqual(cache.get('a')['user_id'],'4')

    def test_failure_drops_cached_account(self):
        fail=[False]
        def read(profile):
            if fail[0]:raise RuntimeError('logged out')
            return {'user_id':'me'}
        cache=AccountCache(read);cache.get('a');fail[0]=True
        with self.assertRaises(RuntimeError):cache.get('a',fresh=True)
        with self.assertRaises(RuntimeError):cache.get('a')

    def test_reconnect_discards_inflight_result(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def read(profile):
            calls.append(profile)
            if len(calls)==1:
                entered.set();release.wait(2)
                return {'user_id':'old'}
            return {'user_id':'current'}
        cache=AccountCache(read)
        worker=threading.Thread(target=lambda:cache.get('a'))
        worker.start();self.assertTrue(entered.wait(1))
        cache.clear();release.set();worker.join(2)
        self.assertEqual(cache.get('a')['user_id'],'current')
        self.assertEqual(len(calls),2)
