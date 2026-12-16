import json
import subprocess
import time
import unittest
from unittest.mock import patch,Mock
from assistant_app import analysis, owner_review as review


class PipelineTests(unittest.TestCase):
    def test_intent_is_scoped(self):
        for text,key in [('小助，审批服务配置ExamplePromptConfig','ExamplePromptConfig'),('请审核服务配置「example_key」','example_key'),('小助，帮我审批一下服务配置 foo-a','foo-a')]:
            self.assertEqual(review.config_key(text),key)
        for text in ['不要审批服务配置X','审批服务配置A 和 B','审批服务配置A然后上线','看看服务配置的图','小助，审批上线单']:
            self.assertIsNone(review.config_key(text))

    def test_lookup_js(self):
        session=Mock()
        session.call.return_value='### Result\n{"ok":true}\n### Page'
        review.query(session,(None,'Key'))
        script=session.call.call_args.args[1]['function']
        self.assertNotIn('review/audit',script)
        js="""
        const assert=require('node:assert/strict');
        globalThis.crypto=require('node:crypto').webcrypto;
        global.location={href:%s};
        const row={reviewId:555,bizId:191,type:1,bizKey:'Key',opTime:123,opName:'user',status:1};
        let rows=[row],detail=row;
        global.fetch=async(path,opt)=>{
          const args=JSON.parse(opt.body||'{}');
          let data;
          if(path.endsWith('/list')){
            assert.equal(args.bizKey,'Key');
            const list=rows.filter(x=>x.status===args.status);
            data={list,canAudit:true,pageInfo:{totalRows:list.length}};
          }else if(path.endsWith('/detail')){
            assert.equal(args.reviewId,555);
            data={...detail,oldContent:'private_old',newContent:'private_new'};
          }else if(path.endsWith('/getuserinfo')) data={uname:'reviewer'};
          else throw Error('unexpected endpoint');
          return {ok:true,json:async()=>({errNo:0,data})};
        };
        (async()=>{
          const read=%s;
          const rec=await read();
          assert.equal(rec.id,555);
          assert.equal(rec.bizId,191);
          assert(!JSON.stringify(rec).includes('private_new'));
          rows=[row,{...row,reviewId:556}];
          assert.equal((await read()).issue,'ambiguous');
          rows=[{...row,bizKey:'KeyExtra'}];
          assert.equal((await read()).issue,'missing');
          rows=[row];detail={...row,bizId:192};
          await assert.rejects(read);
          detail={...row,status:2,reviewName:'other'};rows=[detail];
          assert.equal((await read()).status,2);
        })().catch(e=>{console.error(e);process.exit(1)});
        """%(json.dumps(review.URL),script)
        subprocess.run(['node','-e',js],check=True)

    def test_shared_budget_stops_slot_wait(self):
        gate=analysis.InferenceGate()
        gate.active=gate.limit
        start=time.monotonic()
        with patch.object(analysis,'_CODEX_SLOTS',gate),analysis.model_budget(.05,'校验'):
            with self.assertRaisesRegex(RuntimeError,'校验超时'):
                analysis.Codex().complete('test',{})
            with self.assertRaisesRegex(RuntimeError,'校验超时'):
                analysis.Codex().complete('test',{})
        self.assertLess(time.monotonic()-start,1)

    def test_direct_pipeline_never_submits_or_sends(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from contextlib import nullcontext
        from assistant_app.service import Service,rule_fingerprint
        from tests.test_action_rules import message
        with TemporaryDirectory() as root:
            service=Service(Path(root),sender=Mock())
            cfg=dict(service.config.get(),private_mode='all',browser_pages=['*'],action_rules=[])
            service.config.get=Mock(return_value=cfg)
            service.account_cache.get=Mock(return_value=dict(corp_id='corp',user_id='me'))
            task=service.store.ingest(message(text='小助，审批服务配置Example'),
                inbound=dict(incoming_sender='peer',incoming_revision=rule_fingerprint([])))
            record=dict(id=555,key='Example',bizId=191,status=1,account='me',canAudit=True,
                        submitter='peer',before=5,after=7,digest='hash')
            with patch.object(review,'page',return_value=nullcontext()),patch.object(review,'query',return_value=record) as read,patch.object(analysis.Codex,'complete') as model:
                service.analyze_one(task,Mock())
                service.dispatch_auto_action()
                for _ in range(200):
                    if not service.action_jobs:break
                    time.sleep(.01)
                current=service.store.get(task['id'])
                self.assertEqual(current['status'],'action_blocked',current.get('error'))
                self.assertEqual(current['action']['review_ticket']['record']['id'],555)
                read.assert_called_once_with(None,(None,'Example'))
                model.assert_not_called()
                service.sender.assert_not_called()
