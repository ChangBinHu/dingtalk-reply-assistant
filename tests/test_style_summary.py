import tempfile
import unittest
from pathlib import Path
from assistant_app.memory import Memory
from assistant_app.style_summary import StyleSummary

class Model:
    def __init__(self, value='简短直接，先说结论。', hook=None):
        self.value=value;self.calls=0;self.hook=hook
    def complete(self,prompt,schema):
        self.calls+=1
        if self.hook:self.hook()
        if isinstance(self.value,Exception):raise self.value
        return {'summary':self.value}

class StyleSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.memory=Memory(Path(self.tmp.name)/'memory.db')
        self.task=dict(id='t',profile='a',kind='private',target='c',sender='s',text='怎么做')
        self.add('1')
    def add(self, key, profile='a'):
        self.memory.add(dict(self.task,profile=profile),dict(messageId=key,conversationId='c',text='先确认配置，再处理。'),'learned')
    def test_period_and_incremental(self):
        m=Model();u=StyleSummary(self.memory)
        u.update('a',m,now=100000)
        self.assertEqual(self.memory.style_view('a')['summary'],m.value)
        self.add('2');u.update('a',m,now=100060)
        self.assertEqual(m.calls,1)
        u.update('a',m,now=186400);self.assertEqual(m.calls,2)
        u.update('a',m,now=300000);self.assertEqual(m.calls,2)
        self.assertEqual(self.memory.context(self.task)['summary'],m.value)
        self.assertEqual(self.memory.style_view('b')['summary'],'')
    def test_invalid_output_preserves_summary_and_backs_off(self):
        u=StyleSummary(self.memory);u.update('a',Model(),now=100000)
        self.add('2');m=Model('长'*301)
        u.update('a',m,now=200000)
        self.assertEqual(self.memory.style_view('a')['summary'],Model().value)
        self.assertTrue(self.memory.style_view('a')['error'])
        u.update('a',m,now=200060);self.assertEqual(m.calls,1)
        u.update('a',Model('新风格'),now=200061,force=True)
        self.assertEqual(self.memory.style_view('a')['summary'],'新风格')
    def test_deletion_and_clear_discard_inflight(self):
        u=StyleSummary(self.memory)
        u.update('a',Model(hook=self.memory.clear),now=100000)
        self.assertEqual(self.memory.style_view('a')['summary'],'')
        m=Model();u.update('a',m,now=200000);self.assertEqual(m.calls,0)
        self.add('2');u.update('a',m,now=300000)
        self.memory.remove(self.memory.list()[0]['id'])
        self.assertEqual(self.memory.style_view('a')['summary'],'')
    def test_no_pending_or_other_account(self):
        self.memory.clear();self.add('b','b')
        self.memory.add(self.task,dict(messageId='pending',conversationId='c',text='不确定'),'pending')
        m=Model();StyleSummary(self.memory).update('a',m,now=100000)
        self.assertEqual(m.calls,0)
    def test_failure_keeps_previous_and_retry_works(self):
        u=StyleSummary(self.memory);u.update('a',Model(),now=100000)
        self.add('2');m=Model(RuntimeError('do not expose CLI output'))
        u.update('a',m,now=200000)
        self.assertNotIn('CLI',self.memory.style_view('a')['error'])
        u.update('a',Model('保持短句'),now=203601)
        self.assertEqual(self.memory.style_view('a')['summary'],'保持短句')
    def test_disable_during_generation_discards_result(self):
        enabled=[True]
        model=Model(hook=lambda:enabled.__setitem__(0,False))
        StyleSummary(self.memory).update('a',model,now=100000,allowed=lambda:enabled[0])
        self.assertEqual(self.memory.style_view('a')['summary'],'')
    def test_boundary_300_and_restart(self):
        StyleSummary(self.memory).update('a',Model('字'*300),now=100000)
        self.assertEqual(len(self.memory.style_view('a')['summary']),300)
        self.add('2');model=Model()
        StyleSummary(Memory(self.memory.path)).update('a',model,now=100001)
        self.assertEqual(model.calls,0)

class StyleServiceTests(unittest.TestCase):
    def test_enabled_and_account_scoped(self):
        from unittest.mock import patch
        from assistant_app.service import Service
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            with patch.object(service,'knowledge_profile',return_value='corp:me'),patch.object(service.style_summary,'update') as update:
                service.update_style();update.assert_not_called()
                cfg=service.config.get();cfg['memory_enabled']=True;service.config.save(cfg)
                service.update_style(force=True)
                self.assertEqual(update.call_args.args[0],'corp:me')
                self.assertTrue(update.call_args.kwargs['force'])
                self.assertTrue(update.call_args.kwargs['allowed']())
                cfg['memory_enabled']=False;service.config.save(cfg)
                self.assertFalse(update.call_args.kwargs['allowed']())

class EditableStyleTests(unittest.TestCase):
 def test_manual_survives_incremental_and_stale_save(self):
  with tempfile.TemporaryDirectory() as root:
   m=Memory(Path(root)/'m.db')
   m.save_style('a','不要替我承诺时间。',0)
   initial=m.style_view('a')
   with self.assertRaises(ValueError):m.save_style('a','过期编辑',0)
   with self.assertRaises(ValueError):m.save_style('a','字'*301,initial['updated'])
   task=dict(id='t',profile='a',kind='private',target='c',sender='',text='如何检查配置')
   m.add(task,dict(messageId='1',conversationId='c',text='先看配置。'),'learned')
   u=StyleSummary(m);u.update('a',Model('短句直接。'),now=initial['updated']+86401)
   self.assertEqual(m.style_view('a')['summary'],'不要替我承诺时间。\n短句直接。')
   self.assertEqual(m.context(task)['summary'],m.style_view('a')['summary'])
   current=m.style_view('a')
   u.update('a',Model('旧结果',hook=lambda:m.save_style('a','刚编辑的内容',current['updated'])),force=True)
   self.assertEqual(m.style_view('a')['summary'],'刚编辑的内容')
   m.save_style('a','',m.style_view('a')['updated'])
   self.assertEqual(m.style_view('a')['manual'],'')
