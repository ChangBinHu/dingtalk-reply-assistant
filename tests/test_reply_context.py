import unittest
from unittest.mock import patch
from assistant_app.reply_context import load_context
class ContextTests(unittest.TestCase):
 def task(self):return dict(source='live',profile='p',kind='group',target='c',event_key='p:c:m')
 def test_quote_and_neighbors(self):
  current=dict(messageId='m',conversationId='c',senderId='peer',text='暂时没有',createTime='2026-12-10 16:15:00',quotedMessage={'messageId':'q','conversationId':'c'})
  quoted=dict(messageId='q',conversationId='c',senderId='me',text='还有其他遗漏吗',createTime='2026-12-10 16:10:00')
  rows=[dict(quoted,messageId='earlier'),dict(quoted,messageId='foreign',conversationId='x'),dict(quoted,messageId='later',createTime='2026-12-10 17:00:00'),dict(quoted,messageId='unrelated',senderId='third')]
  with patch('assistant_app.reply_context.details',side_effect=[dict(messagesComplete=True,messages=[current]),dict(messagesComplete=True,messages=[quoted])]),patch('assistant_app.reply_context.nearby',return_value=rows):
   context,sources=load_context(self.task())
  self.assertEqual(context['quotes'][0]['text'],'还有其他遗漏吗')
  self.assertEqual([m['message_id'] for m in context['nearby']],['earlier'])
  self.assertEqual(len(sources),2)
 def test_cross_conversation_quote_rejected(self):
  current=dict(messageId='m',conversationId='c',quotedMessage=dict(messageId='q',conversationId='other'))
  with patch('assistant_app.reply_context.details',return_value=dict(messagesComplete=True,messages=[current])) as read,patch('assistant_app.reply_context.nearby',return_value=[]):
   context,_=load_context(self.task());self.assertEqual(context['quotes'],[]);self.assertEqual(read.call_count,1)
 def test_answer_skips_code_and_resolves(self):
  import tempfile
  from pathlib import Path
  from assistant_app.analysis import Analyzer
  from assistant_app.store import Store
  class Model:
   def complete(self,prompt,schema):
    if 'project_id' in schema['properties']:return dict(intent='answer',project_id='p',confidence=1,keywords=[])
    return dict(summary='对遗漏项的回答',analysis='引用中询问是否还有遗漏，目前没有其他遗漏，无需回复。',reply='',needs_reply=False,uncertainties=[],evidence=[])
  with tempfile.TemporaryDirectory() as root:
   store=Store(Path(root)/'tasks.db');task=store.ingest(dict(key='m',profile='p',kind='group',target='c',sender='同事',text='暂时没有',source='sample'))
   task=store.start_analysis(task['id'],'')
   config=dict(projects=[dict(id='p',name='Crushie',description='',keywords=[],path=root)])
   with patch('assistant_app.analysis.collect_evidence') as collect:
    result=Analyzer(Model()).analyze(task,config,[]);collect.assert_not_called()
   store.finish_analysis(task['id'],result[1],result[2]);saved=store.get(task['id'])
   self.assertEqual(saved['status'],'resolved');self.assertEqual(saved['draft'],'')
   self.assertEqual(store.requeue(saved['id'],saved['version'],'')['status'],'queued')
 def test_cycle_and_missing_quote_are_explicit(self):
  current=dict(messageId='m',conversationId='c',senderId='peer',quotedMessage={'messageId':'m','conversationId':'c'})
  with patch('assistant_app.reply_context.details',return_value=dict(messagesComplete=True,messages=[current])) as read,patch('assistant_app.reply_context.nearby',return_value=[]):
   context,_=load_context(self.task());self.assertTrue(context['notes']);self.assertEqual(read.call_count,1)
  current['quotedMessage']=dict(messageId='q',conversationId='c',text='还有遗漏吗')
  with patch('assistant_app.reply_context.details',side_effect=[dict(messagesComplete=True,messages=[current]),RuntimeError('sensitive')]),patch('assistant_app.reply_context.nearby',return_value=[]):
   context,_=load_context(self.task());self.assertEqual(context['quotes'][0]['text'],'还有遗漏吗');self.assertNotIn('sensitive',str(context))
