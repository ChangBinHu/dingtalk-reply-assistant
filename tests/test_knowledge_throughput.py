import json,tempfile,threading,time,unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge

class ThroughputTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.kb=ChatKnowledge(Path(self.tmp.name)/'kb.db')
 def tearDown(self):self.kb.topics.close();self.tmp.cleanup()
 def msg(self,mid,target='a',day=1,text='退款规则：需要支付凭证。'):
  return dict(profile='p',target=target,key=mid,kind='private',sender='同事',text=text,timestamp=f'2026-12-{day:02} 10:00:00')
 def model(self,fn):
  class Model:
   def complete(self,prompt,schema):return fn(json.loads(prompt.split('\nDATA\n')[1]))
  return Model()
 def ignored(self,d):return dict(groups=[],ignored=[m['key'] for m in d['messages']])
 def test_sparse_window_and_text_budget(self):
  for day in range(1,11):self.kb.ingest(self.msg(str(day),day=day))
  seen=[]
  self.kb.topics.update('p',self.model(lambda d:(seen.append(d) or self.ignored(d))))
  self.assertEqual(len(seen[0]['messages']),8)
  self.assertTrue(all(m['target']=='a' for m in seen[0]['messages']))
  for i in range(10):self.kb.ingest(self.msg('big'+str(i),target='b',text='退款规则：'+'需要凭证'*900))
  seen=[];self.kb.topics.update('p',self.model(lambda d:(seen.append(d) or self.ignored(d))),target='b')
  self.assertLess(len(seen[0]['messages']),10)
  self.assertLessEqual(sum(len(json.dumps(m,ensure_ascii=False)) for m in seen[0]['messages']),24000)
 def test_two_conversations_parallel_and_no_cross_commit(self):
  for target in ['a','b','c']:self.kb.ingest(self.msg(target,target))
  barrier=threading.Barrier(2);seen=[];guard=threading.Lock()
  def complete(d):
   with guard:seen.append(d)
   barrier.wait(timeout=3)
   self.assertEqual(len({m['target'] for m in d['messages']}),1)
   self.assertFalse(self.kb.topics.update('p',self.model(self.ignored)))
   return self.ignored(d)
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(complete),concurrency=2))
  self.assertEqual(len(seen),2);self.assertEqual(self.kb.topics.status('p')['processed'],2)
 def test_failed_conversation_does_not_block_others_or_hot_retry(self):
  self.kb.ingest(self.msg('a','a'));self.kb.ingest(self.msg('b','b'));self.kb.ingest(self.msg('c','c'))
  calls=[]
  def complete(d):
   target=d['messages'][0]['target'];calls.append(target)
   if target=='a':raise RuntimeError('temporary failure')
   return self.ignored(d)
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(complete),concurrency=2))
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(complete),concurrency=2))
  self.assertEqual(calls.count('a'),1);self.assertEqual(self.kb.topics.status('p')['processed'],2)
  self.assertFalse(self.kb.topics.update_parallel('p',lambda:self.model(complete),concurrency=2))
  with self.kb.db() as db:db.execute('UPDATE topic_target_jobs SET attempted=0')
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(self.ignored)))
  self.assertEqual(self.kb.topics.status('p')['pending'],0)
 def test_revocation_keeps_pending_and_close_cancels_both(self):
  for target in ['a','b']:self.kb.ingest(self.msg(target,target))
  barrier=threading.Barrier(3);release=threading.Event();models=[]
  class Model:
   cancelled=False
   def cancel(self):self.cancelled=True;release.set()
   def complete(self,prompt,schema):
    d=json.loads(prompt.split('\nDATA\n')[1]);barrier.wait(timeout=3);release.wait(3)
    return dict(groups=[],ignored=[m['key'] for m in d['messages']])
  def factory():m=Model();models.append(m);return m
  thread=threading.Thread(target=lambda:self.kb.topics.update_parallel('p',factory));thread.start();barrier.wait(timeout=3)
  self.kb.topics.close();thread.join(timeout=4)
  self.assertFalse(thread.is_alive());self.assertTrue(all(m.cancelled for m in models));self.assertEqual(self.kb.topics.status('p')['pending'],2)
 def test_rebuild_continues_existing_run(self):
  for target in ['a','b']:self.kb.ingest(self.msg(target,target))
  job=self.kb.rebuild.start('p');run=job['run']
  self.kb.rebuild.step('p',None,model_factory=lambda:self.model(self.ignored))
  self.kb.rebuild.step('p',None,model_factory=lambda:self.model(self.ignored))
  self.assertEqual(self.kb.rebuild.job('p')['run'],run)
  self.assertEqual(self.kb.rebuild.job('p')['status'],'complete')
 def test_four_parallel_and_adaptive_recovery(self):
  for target in ['a','b','c','d','e']:self.kb.ingest(self.msg(target,target))
  barrier=threading.Barrier(4);seen=[]
  def complete(d):
   seen.append(d['messages'][0]['target']);barrier.wait(timeout=3)
   if d['messages'][0]['target']=='a':raise RuntimeError('rate limited')
   return self.ignored(d)
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(complete)))
  self.assertEqual(len(set(seen)),4)
  control=self.kb.topics.parallel_limits['p'];self.assertEqual(control['limit'],2)
  control['failed_at']=0
  for i in range(3):
   self.kb.ingest(self.msg('recover'+str(i),'recover'+str(i)))
   self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(self.ignored)))
  self.assertEqual(control['limit'],3)
  for i in range(3):
   self.kb.ingest(self.msg('more'+str(i),'more'+str(i)))
   self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(self.ignored)))
  self.assertEqual(control['limit'],4)
 def test_concurrency_config_and_reply_priority(self):
  from assistant_app.config import validate_config
  from assistant_app.service import Service
  from unittest.mock import Mock
  self.assertEqual(validate_config({})['knowledge_concurrency'],4)
  for value in (0,5,True,2.5,'4'):
   with self.assertRaises(ValueError):validate_config({'knowledge_concurrency':value})
  service=object.__new__(Service);service.config=Mock();service.config.get.return_value=validate_config({'knowledge_share':True})
  service.stop_event=threading.Event();service.store=Mock();service.store.reply_work_pending.return_value=True
  service.knowledge_profile=Mock(side_effect=AssertionError('should yield to replies'))
  self.assertFalse(service.update_topics())
  service.knowledge_profile.assert_not_called()
 def test_bad_evidence_does_not_block_valid_facts_or_become_confirmed(self):
  from test_topic_knowledge import group
  self.kb.ingest(self.msg('q','a',text='退款接口需要提供支付凭证吗？'))
  self.kb.ingest(self.msg('a','b'))
  def complete(d):
   m=d['messages'][0];g=group([m['key']],title='退款',conclusion='需要支付凭证')
   g.update(knowledge_type='confirmed',facts=[dict(text='需要支付凭证',evidence=[dict(message_id=m['key'],quote=m['text'])])])
   return dict(groups=[g],ignored=[])
  self.assertTrue(self.kb.topics.update_parallel('p',lambda:self.model(complete)))
  rows={r['target']:r for r in self.kb.topics.list('p')}
  self.assertEqual(rows['a']['knowledge_type'],'tentative');self.assertEqual(rows['a']['facts'],[])
  self.assertEqual(rows['a']['conclusion'],'');self.assertTrue(rows['a']['sources'])
  self.assertEqual(rows['b']['knowledge_type'],'confirmed');self.assertTrue(rows['b']['facts'])
  self.assertEqual(self.kb.topics.parallel_limits['p']['limit'],4)
 def test_failed_oldest_chat_yields_to_unattempted_chats(self):
  for target in ['a','b','c']:self.kb.ingest(self.msg(target,target))
  seen=[]
  def fail(d):seen.append(d['messages'][0]['target']);raise ValueError('invalid sources')
  self.assertFalse(self.kb.topics.update_parallel('p',lambda:self.model(fail),concurrency=1))
  with self.kb.db() as db:db.execute('UPDATE topic_target_jobs SET attempted=1')
  self.assertFalse(self.kb.topics.update_parallel('p',lambda:self.model(fail),concurrency=1))
  self.assertEqual(seen,['a','b'])
