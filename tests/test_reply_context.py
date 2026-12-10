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
  self.assertEqual([m['message_id'] for m in context['nearby']],['earlier','unrelated'])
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

 def test_selection_and_grounded_query(self):
  from assistant_app.reply_context import select_context,retrieval_query,projection
  conversation=dict(quotes=[],nearby=[dict(message_id='a',text='退款接口 /order/refund 返回409'),dict(message_id='b',text='今晚吃饭')])
  plan=dict(context_message_ids=['a','invented'],knowledge_terms=['/order/refund','409','饭','invented.com'])
  selected=select_context(conversation,plan)
  self.assertEqual([m['message_id'] for m in selected['nearby']],['a'])
  query=retrieval_query('这个怎么处理',selected,plan)
  self.assertIn('/order/refund',query);self.assertNotIn('饭',query);self.assertNotIn('invented.com',query)
  self.assertEqual(projection(dict(text='password: hidden'),'候选')['text'],'[敏感内容已省略]')
 def test_lookup_after_context_selection(self):
  from assistant_app.analysis import Analyzer
  calls=[]
  conversation=dict(current=None,quotes=[],nearby=[dict(message_id='a',text='退款接口 /order/refund'),dict(message_id='b',text='无关话题')],notes=[])
  class Model:
   def complete(self,prompt,schema):
    if 'project_id' in schema['properties']:
     self_outer.assertEqual(calls,[])
     return dict(intent='question',project_id='',confidence=0,keywords=[],context_message_ids=['a'],knowledge_terms=['/order/refund'],knowledge_complex=True)
    self_outer.assertIn('历史退款规则',prompt);self_outer.assertNotIn('无关话题',prompt)
    return dict(summary='规则',analysis='按历史规则',reply='请核对退款状态',needs_reply=True,uncertainties=[],evidence=[])
  self_outer=self
  def lookup(query,complex_question=False):
   self.assertTrue(complex_question)
   calls.append(query);return [dict(body='历史退款规则')]
  task=dict(text='这个怎么处理',source='sample',project_id='')
  with patch('assistant_app.analysis.load_context',return_value=(conversation,[])):
   result=Analyzer(Model()).analyze(task,dict(projects=[],knowledge_share=True,_knowledge_lookup=lookup),[])
  self.assertEqual(len(calls),1);self.assertIn('/order/refund',calls[0])
  self.assertEqual(result[2]['knowledge_query'],calls[0])
  self.assertEqual(result[2]['knowledge_budget']['max_items'],10)
  self.assertEqual(len(result[2]['conversation_context']['nearby']),1)
 def test_private_context_keeps_both_sides_and_excludes_old(self):
  current=dict(messageId='m',conversationId='c',senderId='peer',text='这个呢',createTime='2026-12-10 16:15:00')
  rows=[dict(current,messageId='mine',senderId='me',text='退款接口'),dict(current,messageId='old',createTime='2026-12-08 16:15:00')]
  task=dict(self.task(),kind='private')
  with patch('assistant_app.reply_context.details',return_value=dict(messagesComplete=True,messages=[current])),patch('assistant_app.reply_context.conversation_link',return_value=dict(url='dingtalk://x?openConversationId=c')),patch('assistant_app.reply_context.nearby',return_value=rows):
   result,_=load_context(task)
  self.assertEqual([m['message_id'] for m in result['nearby']],['mine'])
