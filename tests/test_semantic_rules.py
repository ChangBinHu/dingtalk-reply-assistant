import unittest,tempfile
from pathlib import Path
from assistant_app.action_rules import semantic_decide,validate_rules,revalidate,fingerprint
from assistant_app.action_tasks import ActionRunner
from tests.test_action_rules import rule,message

class Model:
 def __init__(self,rows):self.rows=rows;self.calls=[]
 def complete(self,prompt,schema):self.calls.append(prompt);return {'rules':self.rows}
def row(id='r',match='yes',operations=None):return dict(id=id,match=match,evidence='检查退款',reason='场景一致',operations=operations if operations is not None else [dict(capability='context',project_id='')])

class SemanticRulesTests(unittest.TestCase):
 def test_empty_keywords_require_semantic_match(self):
  r=rule(keywords=[],capability='auto',project_id='');validate_rules([r],[])
  for match,expected in [('yes','auto'),('no','manual'),('uncertain','manual')]:
   m=Model([row(match=match)]);d=semantic_decide(message(),[r],[],model=m)
   self.assertEqual(d['mode'],expected);self.assertEqual(len(m.calls),1)
  self.assertEqual(semantic_decide(message(),[r],[],model=Model([]))['mode'],'manual')
 def test_hard_filters_before_model(self):
  for r in [rule(exclude=['退款']),rule(keywords=['上线']),rule(account='other'),rule(kind='group')]:
   m=Model([row()]);self.assertEqual(semantic_decide(message(),[r],[],model=m)['mode'],'manual');self.assertFalse(m.calls)
 def test_unknown_tool_project_and_escalation_are_manual(self):
  for ops in [[dict(capability='send',project_id='')],[dict(capability='external',project_id='')],[dict(capability='inspect',project_id='missing')]]:
   self.assertEqual(semantic_decide(message(),[rule(capability='auto')],[],model=Model([row(operations=ops)]))['mode'],'manual')
  self.assertEqual(semantic_decide(message(),[rule(capability='context',project_id='')],[],model=Model([row(operations=[dict(capability='patch',project_id='p')])]))['mode'],'manual')
 def test_conflict_uncertainty_bad_evidence_and_failure(self):
  rules=[rule(capability='auto'),rule(id='b',mode='ignore')]
  self.assertEqual(semantic_decide(message(),rules,[],model=Model([row(),row(id='b',operations=[])]))['mode'],'manual')
  self.assertEqual(semantic_decide(message(),rules,[],model=Model([row(),row(id='b',match='uncertain')]))['mode'],'manual')
  bad=row();bad['evidence']='不存在的内容'
  self.assertEqual(semantic_decide(message(),[rule()],[],model=Model([bad]))['mode'],'manual')
  class Failed:
   def complete(self,*a):raise RuntimeError('offline')
  self.assertEqual(semantic_decide(message(),[rule()],[],model=Failed())['mode'],'manual')
 def test_ignore_uses_semantics_and_revalidation_rejects_change(self):
  r=rule(mode='ignore',keywords=[]);d=semantic_decide(message(),[r],[],model=Model([row(operations=[])]));self.assertEqual(d['mode'],'ignore')
  r=rule(capability='auto',project_id='',keywords=[]);d=semantic_decide(message(),[r],[],model=Model([row()]));revalidate(message(),[r],[],d)
  with self.assertRaises(ValueError):revalidate(message(profile='other'),[r],[],d)
  with self.assertRaises(ValueError):revalidate(message(),[dict(r,instructions='变化')],[],d)
 def test_combined_context_and_documents_are_read_only(self):
  with tempfile.TemporaryDirectory() as tmp:
   file=Path(tmp)/'refund.md';file.write_text('退款需要支付凭证。')
   project=dict(id='kb',kind='knowledge',path=tmp,name='退款资料')
   ops=[dict(capability='context',project_id=''),dict(capability='local',project_id='kb')]
   r=rule(capability='auto',project_id='',keywords=[])
   d=semantic_decide(message(),[r],[project],model=Model([row(operations=ops)]));self.assertEqual(d['mode'],'auto')
   class RunnerModel:
    def complete(self,*args):return dict(summary='完成',findings='核对退款要求',blocked=False,uncertainties=[],evidence=[],edits=[],suggested_checks=[])
   task=dict(text='检查退款',analysis=dict(action_plan=dict(goal='检查退款',missing=[],keywords=['退款'],workflow=d)),snapshot={})
   result=ActionRunner(RunnerModel()).run(task,[project]);self.assertFalse(result['blocked']);self.assertEqual(result['patch'],'');self.assertEqual(file.read_text(),'退款需要支付凭证。')

class AnswerModeTests(unittest.TestCase):
 def test_answer_can_read_and_reply_but_not_approve(self):
  r=rule(mode='answer',capability='auto',project_id='',keywords=[])
  validate_rules([r],[])
  self.assertTrue(r['auto_reply'])
  d=semantic_decide(message(),[r],[],model=Model([row()]))
  self.assertEqual(d['mode'],'answer')
  revalidate(message(),[r],[],d)
  for changes in [dict(mode='auto'),dict(op_approval=True),dict(operations=[dict(capability='patch',project_id='p')])]:
   with self.assertRaises(ValueError):revalidate(message(),[r],[dict(id='p')],dict(d,**changes))
  d=semantic_decide(message(),[r],[],model=Model([dict(row(),business_write=True,question_match=True)]))
  self.assertNotIn('approval_rule',d)
  self.assertTrue(d['prepare_required'])
  for extra in [dict(op_account='test'),dict(capability='patch',project_id='p'),dict(capability='external')]:
   with self.assertRaises(ValueError):validate_rules([dict(r,**extra)],[dict(id='p')])

 def test_manual_and_ignore_never_grant_writes_or_replies(self):
  for mode in ['manual','ignore']:
   for changes in [dict(auto_reply=True),dict(op_account='test')]:
    with self.assertRaises(ValueError):validate_rules([rule(mode=mode,capability='auto',project_id='',**changes)],[])
