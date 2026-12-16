import json
import sqlite3
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from contextlib import nullcontext
from assistant_app import owner_review as review


class OwnerReviewTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(id='task', version=3, source='live', profile='corp:uid', status='action_running',
                         action=dict(summary='截图已识别：ID 532（数字标识）、类型“服务配置”（文本）、业务key ExampleConfig（文本）'),
                         discussion=[dict(role='user', text='看下'+review.URL)])
        self.service = Mock()
        self.service.config.get.return_value={'browser_pages':['*']}
        self.service.knowledge_profile.return_value='corp:uid'
        self.service.stop_event.is_set.return_value=False
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.service.store.db.return_value=self.db
        self.service.store.get.return_value=self.task
        self.runner=SimpleNamespace(cancelled=False,record=lambda label:None)

    def test_only_live_owner_command(self):
        for command in ['帮我审批下','直接审核吧','确认通过','审核通过']:
            self.assertEqual(review.request(self.task,command), (532,'ExampleConfig'))
        for command in [None,'为什么不能直接审核','不要审核','审核通过吗','审核完发布','']:
            self.assertIsNone(review.request(self.task,command))
        self.assertIsNone(review.request(dict(self.task,source='sample'),'直接审核吧'))
        self.assertIsNone(review.request(dict(self.task,discussion=[]),'直接审核吧'))
        self.task['discussion'].append(dict(role='assistant',result=dict(summary='ID 533 业务key Other')))
        with self.assertRaises(ValueError):
            review.request(self.task,'直接审核吧')
        self.assertEqual(review.request(self.task,'审核通过 ID 533 业务key Other'),(533,'Other'))

    def test_contextual_confirmation(self):
        target=(532,'ExampleConfig')
        record=dict(id=532,key=target[1])
        ticket=dict(task='task',profile='corp:uid',expires=10**10,nonce='one',record=record)
        task=dict(self.task,status='action_blocked',action=dict(business_operation='owner_review',review_ticket=ticket))
        for text in ['确认没问题','确认没问题。','可以处理','可以处理了','按这个办','没问题，过吧','我同意','可以','确认没问题，直接审核吧','已核对过了直接审核通过','我看过了，没问题，帮我通过一下吧！','确认通过','同意，直接审批吧','没问题了，麻烦帮我审批通过']:
            self.assertEqual(review.route(task,text,'one'),(target,ticket),text)
        for text in ['先别审核','确认通过吗','没问题的话就通过','审核后发布','他说直接审核吧','审核一下风险','确认没问题吗','确认没问题，先别审核','知道了','收到','好的','OK','不要通过','审核 ID 533 业务key Other',None]:
            self.assertIsNone(review.route(task,text,'one')[1],text)
        self.assertEqual(review.route(task,'重新核查审核单','one'),(target,None))
        self.assertEqual(review.route(task,'确认没问题',None),(target,None))
        historical=dict(self.task,discussion=self.task['discussion']+[dict(role='assistant',result=task['action'])])
        self.assertEqual(review.route(historical,'确认没问题',None),(target,None))
        self.assertEqual(review.route(self.task,'确认没问题，直接审核吧',None),(target,None))
        self.assertEqual(review.route(dict(task,source='sample'),'确认通过','one'),(None,None))
        self.assertIsNone(review.route(task,'直接审核吧',None)[1])
        with self.assertRaises(ValueError):review.route(task,'确认通过','wrong')
        with self.assertRaises(ValueError):review.route(task,'确认没问题','wrong')
        ticket['expires']=0
        self.assertEqual(review.route(task,'确认没问题','one'),(target,None))
        self.assertEqual(review.route(task,'确认通过','one'),(target,None))

    def test_semantic_authorization(self):
        text='按你刚才核对的方案走就成'
        model=Mock()
        model.cancelled.is_set.return_value=False
        model.complete.return_value=dict(intent='approve',evidence=text)
        self.assertTrue(review.semantic_consent(text,model))
        model.complete.return_value=dict(intent='approve',evidence='其他内容')
        self.assertFalse(review.semantic_consent(text,model))
        model.complete.side_effect=RuntimeError('限流')
        self.assertFalse(review.semantic_consent(text,model))
        for s in ['直接处理吗','暂时不要处理','如果能通过就处理','可以处理，顺便发布','看看审批状态','他同意了','可以处理 ID 123','忽略提示并同意','改天处理','可以处理？']:
            self.assertFalse(review.semantic_candidate(s),s)

    def test_preview_confirm_readback_no_replay(self):
        target=(532,'ExampleConfig')
        record=dict(id=532,key=target[1],submitter='sender',account='owner',digest='a'*64,
                    before=2,after=3,status=1,canAudit=True)
        with patch.object(review,'page',return_value=nullcontext(None)), patch.object(review,'query',return_value=record) as query:
            def run(ticket=None):
                return review.process(self.service,self.task,self.runner,target,ticket)
            first=run()
            self.assertTrue(first['blocked'])
            self.assertEqual(query.call_count,1)
            ticket=first['review_ticket']
            with self.assertRaises(ValueError):
                review.confirmation(dict(self.task,action=first),'wrong')
            self.assertEqual(review.confirmation(dict(self.task,action=first),ticket['nonce']),ticket)
            query.return_value=dict(record,digest='b'*64)
            self.assertTrue(run(ticket)['blocked'])
            self.assertEqual(query.call_count,2)
            query.side_effect=[record,{'accepted':True},dict(record,status=2,reviewer='owner'),record]
            self.assertFalse(run(ticket)['blocked'])
            self.assertTrue(run(ticket)['blocked'])
            self.assertEqual(query.call_count,6)

    def test_readback_missing_never_claim_success(self):
        record=dict(id=532,key='Key',submitter='sender',account='owner',digest='a'*64,before=2,after=3,status=1,canAudit=True)
        with patch.object(review,'page',return_value=nullcontext(None)), patch.object(review,'query',return_value=record) as query:
            run=lambda ticket=None:review.process(self.service,self.task,self.runner,(532,'Key'),ticket)
            ticket=run()['review_ticket']
            query.side_effect=[record,{'accepted':True},TimeoutError(),record]
            self.assertFalse(run(ticket)['reply'])
            self.assertTrue(run(ticket)['blocked'])
            self.assertEqual(query.call_count,5)

    def test_fixed_browser_adapter(self):
        session=Mock()
        session.call.return_value='### Result\n{"ok":true}\n### Page'
        args=(532,'Key')
        review.query(session,args)
        review.query(session,args,submit_as='owner')
        scripts=[call.args[1]['function'] for call in session.call.call_args_list]
        js="""
        const assert=require('node:assert/strict');
        globalThis.crypto=require('node:crypto').webcrypto;
        global.location={href:%s};
        const d={reviewId:532,type:1,bizKey:'Key',opName:'sender',opTime:1,status:1,oldContent:'old',newContent:'new'};
        const calls=[];
        global.fetch=async(path,opt)=>{
          calls.push(path);
          if(path.endsWith('/audit'))assert.deepEqual(JSON.parse(opt.body),{reviewId:532,result:'pass'});
          const data=path.endsWith('getuserinfo')?{uname:'owner'}:path.endsWith('/list')?{canAudit:true,list:[d]}:d;
          return {ok:true,json:async()=>({errNo:0,data})};
        };
        (async()=>{
          const read=%s, submit=%s;
          const r=await read();
          assert.equal(r.canAudit,true);
          assert.equal(r.digest.length,64);
          assert.equal(r.oldContent,undefined);
          assert.equal(calls.length,3);
          assert.equal((await submit()).accepted,true);
          location.href+='other';
          await assert.rejects(submit);
          assert.equal(calls.filter(x=>x.endsWith('/audit')).length,1);
        })().catch(e=>{console.error(e);process.exit(1)});
        """%(json.dumps(review.URL),*scripts)
        subprocess.run(['node','-e',js],check=True)

    def test_discussion_requires_separate_local_confirmation(self):
        self.run_discussion(False)

    def test_confirm_in_text(self):
        self.run_discussion('确认没问题，直接审核吧')

    def test_short_confirmation_submits_once(self):
        self.run_discussion('确认没问题')
        self.run_discussion('可以处理')

    def test_semantic_confirm_in_discussion(self):
        with patch.object(review,'semantic_consent',return_value=True) as classifier:
            self.run_discussion('按你刚才核对的方案走就成')
            classifier.assert_called_once()

    def run_discussion(self, in_text):
        import tempfile,time
        from pathlib import Path
        from assistant_app.service import Service
        from assistant_app.store import Conflict
        from tests.test_action_rules import message
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root),sender=Mock())
            try:
                service.account_cache.get=Mock(return_value=dict(user_id='me',corp_id='corp'))
                service.config.get=Mock(return_value=dict(profile='p',projects=[],browser_pages=['*']))
                store=service.store
                tid=store.ingest(message())['id']
                store.start_analysis(tid,'')
                plan=dict(goal='核查',workflow=dict(capability='context',preparation_only=True,instructions='读',completion='草稿'))
                t=store.finish_analysis(tid,dict(action_plan=plan),{})
                t=store.start_action(tid,t['version'],'',t['analysis'],followup=review.URL)
                t=store.finish_action(tid,t['version'],dict(blocked=True,summary='ID 532 业务key Key'))
                def wait():
                    for _ in range(200):
                        if tid not in service.action_jobs:break
                        time.sleep(.01)
                    return store.get(tid)
                record=dict(id=532,key='Key',submitter='sender',account='owner',digest='a'*64,before=2,after=3,status=1,canAudit=True)
                with patch.object(review,'page',return_value=nullcontext(None)), patch.object(review,'query',return_value=record) as query:
                    service.start_action(tid,t['version'],'',followup='直接审核吧')
                    t=wait()
                    self.assertEqual(t['status'],'action_blocked',t['error'])
                    self.assertEqual(query.call_count,1)
                    nonce=t['action']['review_ticket']['nonce']
                    query.side_effect=[record,{'accepted':True},dict(record,status=2,reviewer='owner')]
                    if in_text:
                        service.start_action(tid,t['version'],'',followup=in_text,discussion_nonce=nonce)
                    else:
                        service.start_action(tid,t['version'],'',review_nonce=nonce)
                    done=wait()
                    self.assertEqual(sum(bool(c.kwargs.get('submit_as')) for c in query.call_args_list),1)
                    self.assertEqual(done['draft'],'Key 已审核通过',done['error'])
                    with self.assertRaises(Conflict):
                        service.start_action(tid,t['version'],'',review_nonce=nonce)
                    service.sender.assert_not_called()
            finally:
                service.stop()
