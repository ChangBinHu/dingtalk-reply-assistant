import tempfile
import unittest
import time
from pathlib import Path
from unittest.mock import Mock, patch

from assistant_app import message_batch as batch
from assistant_app.service import Service
from assistant_app.store import Conflict
from tests.test_op_approval import URL


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Service(Path(tmp.name), sender=Mock(), analyzer=Mock())
        self.addCleanup(self.s.stop)
        self.store = self.s.store

    def add(self, mid, text, sender='peer', target='group'):
        self.s.receive(dict(key=target+':'+mid, source='live', kind='group', sender='同事',
                            sender_id=sender, target=target, direct_mention=True, text=text), 'corp:me','me')
        return self.store.list()[0]

    def test_quiet_window_and_boundaries(self):
        a=self.add('a','退款失败')
        b=self.add('b','报错如下')
        self.assertFalse(self.s.dispatch_analysis())
        self.add('c','另一个人的消息','other')
        self.add('d','测试')
        self.add('e','其他群',target='another')
        order=self.add('f','@同事 '+URL)
        self.assertEqual([x['id'] for x in self.store.batch_candidates(a)],[a['id'],b['id']])
        self.assertFalse(order['snapshot'].get('collect'))

    def test_atomic_merge_replay_and_stale_change(self):
        a=self.add('a','退款失败')
        b=self.add('b','状态码 500')
        self.store.finish_batch([[a,b]])
        merged=self.store.get(b['id'])
        self.assertEqual(merged['text'],'退款失败\n状态码 500')
        self.assertEqual(merged['event_key'],b['event_key'])
        self.assertEqual(self.store.get(a['id'])['status'],'resolved')
        self.assertEqual(self.store.next_queued()['id'],b['id'])
        self.assertEqual(self.store.get(a['id'])['text'],a['text'])
        with self.assertRaises(Conflict):self.store.finish_batch([[a,b]])
        c=self.add('c','异常')
        d=self.add('d','超时')
        self.store.dismiss(d['id'],d['version'])
        with self.assertRaises(Conflict):self.store.finish_batch([[c,d]])
        self.assertEqual(self.store.get(c['id'])['status'],'queued')

    def test_batch_then_single_analysis(self):
        a=self.add('a','退款失败')
        b=self.add('b','具体报错如下')
        c=self.add('c','今天谁值班')
        self.s.rule_planner=Mock(return_value=dict(mode='manual',revision='',rule_ids=[]))
        self.s.analyzer.analyze.return_value=('',dict(reply='草稿'),{})
        with self.store.db() as db:
            db.execute('UPDATE tasks SET created=created-10')
        with patch.object(batch,'partition',side_effect=lambda rows,_:[rows[:2],rows[2:]]) as classify:
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                while self.s.dispatch_analysis():pass
                if not self.s.analysis_jobs and not self.store.next_queued():break
                time.sleep(.01)
        classify.assert_called_once()
        self.assertEqual(self.s.analyzer.analyze.call_count,2)
        self.assertEqual(self.store.get(b['id'])['status'],'review')
        self.assertEqual(len(self.store.get(b['id'])['snapshot']['batch']),2)
        self.assertEqual(self.store.get(c['id'])['text'],c['text'])
        self.s.sender.assert_not_called()

    def test_verified_images_in_both_orders(self):
        from assistant_app.reply_context import load_context
        from assistant_app.analysis import conversation_images
        from assistant_app.auto_reply import check_latest
        from datetime import datetime,timedelta
        def download(args, root):
            Path(args[args.index('--output')+1]).write_bytes(b'\x89PNG\r\n\x1a\nimage')
        for image_first in (True,False):
            texts=['[图片消息](mediaId=demo)','退款为什么失败？']
            if not image_first:texts.reverse()
            items=[self.add(str(image_first)+str(i),txt) for i,txt in enumerate(texts)]
            rows={}
            for i,t in enumerate(items):
                mid=t['event_key'].split(':')[-1]
                image=t['text'].startswith('[图片')
                rows[mid]=dict(messageId=mid,conversationId='group',senderId='peer',text=t['text'],
                    createTime=(datetime.now()-timedelta(seconds=3-i)).strftime('%Y-%m-%d %H:%M:%S'),
                    messageType='image' if image else 'text',
                    resourceRefs=[dict(resourceIdType='mediaId',resourceId='demo')] if image else [])
            def read(t):
                return dict(complete=True,messagesComplete=True,messages=[rows[t['event_key'].split(':')[-1]]])
            with patch.object(batch,'details',side_effect=read),patch('assistant_app.reply_context.details',side_effect=read), \
                 patch('assistant_app.reply_context.nearby',return_value=[]),patch('assistant_app.message_images.download',download), \
                 patch('assistant_app.message_images.prefix',return_value=[]),patch.object(batch,'Codex') as model:
                model.return_value.complete.return_value=dict(join_previous=[True])
                grouped=batch.partition(items,'')
                self.assertEqual(grouped,[items])
                self.assertEqual(len(model.call_args.kwargs['images']),1)
                self.store.finish_batch(grouped)
                task=self.store.get(items[-1]['id'])
                ctx,sources=load_context(task)
                with conversation_images(task,ctx,sources,Mock()) as (images,state):
                    self.assertEqual(len(images),1)
                    self.assertTrue(Path(images[0]).exists())
                    self.assertEqual(state['origins'][0]['message_id'],str(image_first)+('0' if image_first else '1'))
                self.assertFalse(Path(images[0]).exists())
                self.assertTrue(check_latest(task,list(rows.values()),'me','group'))
                self.assertFalse(check_latest(task,list(rows.values())[1:],'me','group'))
                self.assertFalse(check_latest(task,list(rows.values())+[dict(list(rows.values())[-1],messageId='new')],'me','group'))

    def test_split_and_fail_closed(self):
        tasks=[self.add(str(i),txt) for i,txt in enumerate(['退款失败','提示超时','另外明天谁值班'])]
        def read(t):
            mid=t['event_key'].split(':')[-1]
            return dict(complete=True,messagesComplete=True,messages=[dict(messageId=mid,
                conversationId='group',senderId='peer',createTime='2026-12-16 16:00:0'+mid)])
        single=[[t] for t in tasks]
        with patch.object(batch,'details',side_effect=read),patch.object(batch,'Codex') as model:
            model.return_value.complete.return_value=dict(join_previous=[True,False])
            self.assertEqual(batch.partition(tasks,''),[tasks[:2],tasks[2:]])
            for flags in ([True],['yes',True],None):
                model.return_value.complete.return_value=dict(join_previous=flags)
                self.assertEqual(batch.partition(tasks,''),single)
            model.return_value.complete.side_effect=RuntimeError('unavailable')
            self.assertEqual(batch.partition(tasks,''),single)
        with patch.object(batch,'details',return_value={'messages':[]}),patch.object(batch,'Codex') as model:
            self.assertEqual(batch.partition(tasks,''),single)
            model.assert_not_called()

    def test_split_keywords_do_not_create_authorization(self):
        from assistant_app.action_rules import candidates
        from tests.test_action_rules import rule
        a=self.add('a','退款')
        b=self.add('b','检查')
        self.store.finish_batch([[a,b]])
        task=self.store.get(b['id'])
        self.assertFalse(candidates(task,[rule(kind='group',target='group')]))

    def test_private_reconciliation_does_not_drop_pending_or_split_question(self):
        from assistant_app.reply_state import reply_resolution
        rows=[dict(conversationId='c',senderId='peer',text='问题',messageId=str(i),
                   createTime='2026-12-16 18:00:0'+str(i)) for i in range(2)]
        for state in [dict(collect=True),dict(next_topic='1')]:
            task=dict(event_key='corp:peer:0',kind='private',target='peer',status='queued',snapshot=state)
            self.assertEqual(reply_resolution(task,rows,'me','c'),(False,''))
