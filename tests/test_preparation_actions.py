import tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.action_rules import semantic_decide,plan_default_action,revalidate
from assistant_app.service import Service
from assistant_app.action_tasks import ActionRunner
from assistant_app.store import Conflict
from tests.test_action_rules import message,rule
from tests.test_semantic_rules import Model,row

class PreparationTests(unittest.TestCase):
 def test_uncertain_and_conflicting_rules_use_context_only(self):
  for rules,rows in [([rule()],[row(match='uncertain')]),([rule(),rule(id='b',mode='ignore')],[row(),row(id='b',operations=[])])]:
   t=message();d=semantic_decide(t,rules,[],model=Model(rows))
   self.assertTrue(d['prepare_required'])
   plan=dict(goal='处理退款',missing=['订单号'])
   d=plan_default_action(t,d,plan,[])
   self.assertTrue(d['preparation_only']);self.assertEqual(d['operations'],[dict(capability='context',project_id='')])
   self.assertEqual(plan['missing'],[]);self.assertEqual(plan['original_missing'],['订单号'])
   revalidate(dict(t,analysis=dict(action_plan=plan)),rules,[],d)
   with self.assertRaises(ValueError):revalidate(dict(t,analysis=dict(action_plan=plan)),rules,[],dict(d,operations=[dict(capability='patch',project_id='x')]))
 def test_automatic_preparation_keeps_plan_draft_and_does_not_send(self):
  for match in ('uncertain','conflict'):
   with self.subTest(match=match),tempfile.TemporaryDirectory() as tmp:
    rules=[rule()] if match=='uncertain' else [rule(),rule(id='b',mode='ignore')]
    rows=[row(match='uncertain')] if match=='uncertain' else [row(),row(id='b',operations=[])]
    class Analyzer:
     def analyze(self,*args):return '',dict(needs_reply=False,action_plan=dict(goal='',title='退款核对',missing=['订单号'])),{}
    class ResultModel:
     def complete(self,*args):return dict(summary='方案待确认',findings='缺少订单号，未退款',handling_plan=['先核对订单号与支付凭证','确认后再处理'],reply='请补充订单号，我先核对对应支付信息。',blocked=False,uncertainties=['订单号'],evidence=[],edits=[dict(path='unsafe',before='a',after='b')],suggested_checks=[])
    service=Service(Path(tmp),analyzer=Analyzer(),sender=lambda *a:(_ for _ in ()).throw(AssertionError('must not send')))
    service.config.save(dict(service.config.get(),action_rules=[dict(r,capability='context',project_id='') for r in rules]))
    service.account_cache.get=lambda *a,**k:dict(corp_id='corp',user_id='me')
    service.rule_planner=lambda task,rules,projects,*a,**k:semantic_decide(task,rules,projects,model=Model(rows))
    try:
     with patch('assistant_app.service.Codex.complete',return_value={'neutral':True}),patch('assistant_app.service.ActionRunner',lambda:ActionRunner(ResultModel())):
      task=service.store.ingest(message());service.worker=threading.Thread(target=service.work,daemon=True);service.worker.start()
      end=time.monotonic()+5
      while time.monotonic()<end:
       saved=service.store.get(task['id'])
       if saved['status']=='action_blocked':break
       time.sleep(.02)
      self.assertEqual(saved['status'],'action_blocked',saved.get('error'))
      self.assertTrue(saved['action']['handling_plan']);self.assertTrue(saved['draft'])
      self.assertEqual(saved['action']['patch'],'');self.assertEqual(saved['action']['files'],[])
      self.assertEqual(saved['analysis']['action_plan']['execution_mode'],'auto')
      with self.assertRaises(Conflict):service.store.claim_send(task['id'],saved['version'],False)
      saved=service.store.edit_draft(task['id'],saved['version'],'待确认草稿')
      self.assertEqual(saved['draft'],'待确认草稿')
      sent=[]
      service.sender=lambda t:sent.append(t) or 'mock-receipt'
      with self.assertRaises(Conflict):service.approve(task['id'],saved['version']-1,True)
      replied=service.approve(task['id'],saved['version'],True)
      self.assertEqual(replied['status'],'action_replied')
      self.assertEqual(replied['draft'],'')
      self.assertEqual(replied['action'],saved['action'])
      self.assertEqual(replied['reply_history'][-1]['text'],'待确认草稿')
      self.assertEqual(service.activity()['total'],0)
      with self.assertRaises(Conflict):service.approve(task['id'],replied['version'],True)
      self.assertEqual(len(sent),1)
      resumed=service.store.start_action(task['id'],replied['version'],'',replied['analysis'])
      self.assertNotEqual(resumed['send_uuid'],sent[0]['send_uuid'])
      self.assertEqual(resumed['reply_history'],replied['reply_history'])
    finally:service.stop()
 def test_group_and_sample_boundaries(self):
  with tempfile.TemporaryDirectory() as tmp:
   service=Service(Path(tmp),sender=lambda t: (_ for _ in ()).throw(TimeoutError()))
   try:
    for key,source,reply in [('sample','sample','测试'),('empty','live',''),('group','live','请补充')]:
     store=service.store
     tid=store.ingest(message(key=key,kind='group',source=source))['id']
     store.start_analysis(tid,'')
     t=store.finish_analysis(tid,dict(needs_reply=False,action_plan={'goal':'核对记录'}),{})
     t=store.start_action(tid,t['version'],'',t['analysis'])
     t=store.finish_action(tid,t['version'],dict(blocked=True,reply=reply))
     if key=='group':
      t=service.approve(tid,t['version'],True)
      self.assertEqual(t['status'],'send_unknown')
      self.assertFalse(t['reply_history'])
     with self.assertRaises(Conflict):store.claim_send(tid,t['version'],True)
   finally:service.stop()
