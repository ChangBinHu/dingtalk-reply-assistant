from pathlib import Path
import unittest
from unittest.mock import patch
from assistant_app.analysis import Analyzer
from assistant_app.action_tasks import ActionRunner


class RelatedImages(unittest.TestCase):
    def setUp(self):
        self.task=dict(source='live',profile='p',kind='group',target='c',event_key='p:c:m',
                       text='在base环境配一下上面两个tas配置吧',snapshot={},discussion=[],
                       analysis=dict(action_plan=dict(goal='核查', workflow=dict(capability='context'))))
        self.current=dict(messageId='m',conversationId='c',senderId='a',createTime='2026-12-12 15:57:10',text=self.task['text'])
        self.photo=dict(self.current,messageId='i',createTime='2026-12-12 15:46:07',text='[图片消息]'*2,
                        messageType='richText',resourceRefs=[dict(resourceIdType='mediaId',resourceId=i) for i in '12'])
        self.rows=[self.photo,dict(self.photo,messageId='x',senderId='b')]
        self.paths=[]
        def download(args,root):
            path=Path(args[args.index('--output')+1])
            path.write_bytes(b'\x89PNG\r\n\x1a\n')
            self.paths.append(path.with_suffix('.png'))
        def details(t):
            return dict(complete=True,messagesComplete=True,messages=[self.current if t['event_key'].endswith(':m') else self.photo])
        for name,func in [('reply_context.details',details),('reply_context.nearby',lambda *_:self.rows),
                          ('message_images.download',download)]:
            mock=patch('assistant_app.'+name,side_effect=func)
            mock.start()
            self.addCleanup(mock.stop)

    def test_initial(self):
        with patch.object(Analyzer,'_analyze',return_value=('',{},{})) as analyze:
            state=Analyzer().analyze(self.task,{},[])[2]['images']
            self.assertEqual(state['count'],2)
            self.assertEqual(analyze.call_args.args[3],list(map(str,self.paths)))
        self.assertFalse(any(p.exists() for p in self.paths))

    def test_followup_old_task_and_cleanup_on_error(self):
        self.task.update(text='帮忙核查',discussion=[dict(role='user',text='使用老师图片中配置')])
        self.current.update(text=self.task['text'])
        with patch('assistant_app.action_tasks.Codex') as model:
            model.return_value.complete.side_effect=RuntimeError('stop')
            with self.assertRaisesRegex(RuntimeError,'stop'):ActionRunner().run(self.task,None)
            self.assertEqual(len(self.paths),2)
            self.assertEqual(model.call_args.kwargs['images'],list(map(str,self.paths)))
        self.assertFalse(any(p.exists() for p in self.paths))

    def test_reject_other_sender_stale_mismatch_and_unrelated(self):
        for change in [dict(senderId='b'),dict(createTime='2026-12-12 12:00:00'),dict(messageId='wrong'),dict(conversationId='d')]:
            self.rows=[dict(self.photo,**change)]
            with patch.object(Analyzer,'_analyze',return_value=('',{},{})):
                Analyzer().analyze(self.task,{},[])
        self.rows=[self.photo]
        self.task.update(text='周末愉快')
        self.current.update(text=self.task['text'])
        with patch('assistant_app.analysis.Codex') as model, patch.object(Analyzer,'_analyze',return_value=('',{},{})):
            model.return_value.complete.return_value=dict(image_ids=['foreign'])
            Analyzer().analyze(self.task,{},[])
        self.assertEqual(self.paths,[])

    def test_semantic_lookup_no_image_words_or_snapshot(self):
        self.current['text']=self.task['text']='这个异常原因能定位吗'
        self.task['discussion']=[dict(role='user',text='再核对下前因后果')]
        self.rows=[self.photo]
        with patch('assistant_app.action_tasks.Codex') as model:
            model.return_value.complete.side_effect=[dict(image_ids=['i','foreign']),RuntimeError('stop')]
            with self.assertRaisesRegex(RuntimeError,'stop'):ActionRunner().run(self.task,None)
            self.assertEqual(len(self.paths),2)
            self.assertEqual(model.return_value.complete.call_count,2)
