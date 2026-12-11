import tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.action_rules import semantic_decide,plan_default_action,revalidate
from assistant_app.service import Service
from assistant_app.action_tasks import ActionRunner
from tests.test_action_rules import message,rule
from tests.test_semantic_rules import Model as RuleModel,row

class Planner:
 def __init__(self,ops=None):self.ops=ops or [dict(capability='context',project_id='')]
 def complete(self,*a):return dict(operations=self.ops,instructions='核对聊天材料，整理公告草稿，不发布',completion='展示草稿和待确认项，未发布',missing=[])

class DefaultTests(unittest.TestCase):
 def plan(self):return dict(goal='整理上线排期公告草稿',missing=[],keywords=['排期'])
 def test_no_rules_and_all_no_choose_context(self):
  task=message();plan=self.plan()
  for rules,model in [([],None),([rule()],RuleModel([row(match='no')]))]:
   d=semantic_decide(task,rules,[],model=model);self.assertTrue(d['no_rule_match'])
   d=plan_default_action(task,d,plan,[],model=Planner());self.assertEqual(d['mode'],'auto');self.assertEqual(d['capability'],'context')
   revalidate(dict(task,analysis=dict(action_plan=plan)),rules,[],d)
   with self.assertRaises(ValueError):revalidate(dict(task,text='不同目标',analysis=dict(action_plan=plan)),rules,[],d)
   with self.assertRaises(ValueError):revalidate(dict(task,analysis=dict(action_plan=plan)),[rule(id='changed')],[],d)
 def test_manual_ignore_uncertain_and_sample_do_not_fall_through(self):
  for mode,match in [('manual','yes'),('ignore','yes')]:
   d=semantic_decide(message(),[rule(mode=mode,capability='context',project_id='')],[],model=RuleModel([row(match=match,operations=[] if mode=='ignore' else None)]))
   self.assertFalse(d.get('no_rule_match'));self.assertFalse(plan_default_action(message(),d,self.plan(),[],model=Planner()).get('default_action'))
  d=semantic_decide(message(source='sample'),[],[]);self.assertFalse(d.get('no_rule_match'))
 def test_missing_unknown_tool_and_project_stay_manual(self):
  task=message();d=semantic_decide(task,[],[])
  for ops in [[dict(capability='send',project_id='')],[dict(capability='inspect',project_id='missing')]]:
   self.assertEqual(plan_default_action(task,d,self.plan(),[],model=Planner(ops))['preparation_only'],True)
  self.assertTrue(plan_default_action(task,d,dict(self.plan(),missing=['对象不明确']),[],model=Planner())['preparation_only'])
 def test_unmatched_task_starts_without_click_and_never_sends(self):
  with tempfile.TemporaryDirectory() as tmp:
   calls=[]
   class Analyzer:
    def analyze(self,*a):return '',dict(needs_reply=False,action_plan=self_plan),{}
   self_plan=self.plan()
   class ResultModel:
    def complete(self,*a):calls.append(1);return dict(summary='公告草稿已整理',findings='草稿待发布',blocked=False,uncertainties=[],evidence=[],edits=[],suggested_checks=[])
   service=Service(Path(tmp),analyzer=Analyzer(),sender=lambda *a:(_ for _ in ()).throw(AssertionError('must not send')))
   service.account_cache.get=lambda *a,**k:dict(corp_id='corp',user_id='me')
   real=plan_default_action
   try:
    with patch('assistant_app.service.plan_default_action',lambda *a,**k:real(*a,**dict(k,model=Planner()))),patch('assistant_app.service.ActionRunner',lambda:ActionRunner(ResultModel())):
     task=service.store.ingest(message());service.worker=threading.Thread(target=service.work,daemon=True);service.worker.start()
     deadline=time.monotonic()+6
     while time.monotonic()<deadline:
      saved=service.store.get(task['id'])
      if saved['status']=='action_done':break
      time.sleep(.02)
     self.assertEqual(saved['status'],'action_done',saved.get('error'))
     self.assertTrue(saved['snapshot']['rule_decision']['default_action']);self.assertEqual(len(calls),1)
     self.assertEqual(saved['action']['patch'],'');self.assertFalse(saved['analysis']['action_plan']['allow_patch'])
     self.assertEqual(saved['analysis']['action_plan']['workflow']['capability'],'context')
   finally:service.stop()
