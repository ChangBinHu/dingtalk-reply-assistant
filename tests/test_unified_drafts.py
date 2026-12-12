import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant_app.service import Service
from assistant_app.knowledge_quality import REPLY_GUIDANCE


class UnifiedDraftTests(unittest.TestCase):
    def test_each_round_uses_current_account_style_without_persisting_it(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        service = Service(Path(tmp.name),sender=lambda _: self.fail("no delivery"))
        self.addCleanup(service.stop)
        service.account_cache.get=lambda *a,**kw: dict(corp_id='corp',user_id='me')
        profile='corp:me'
        store=service.store
        item=store.ingest(dict(source='sample',kind='private',profile=profile,target='local-sample',
                               key='1',text='原入口怎么打不开',sender='试运行'))
        store.start_analysis(item['id'],'')
        workflow=dict(capability='context',instructions='核对',completion='给出答案')
        plan=dict(goal='检查入口',workflow=workflow,missing=[])
        item=store.finish_analysis(item['id'],dict(action_plan=plan),dict(chat_knowledge=[dict(body='入口已更换')]))
        prompts=[]
        def complete(_,prompt,schema):
            prompts.append(prompt)
            return dict(summary='已核对',findings='入口已更换',reply='换新入口试下',blocked=False,
                        uncertainties=[],handling_plan=[],evidence=[],edits=[],suggested_checks=[])
        with patch('assistant_app.action_tasks.Codex.complete',complete):
            for i,style in enumerate(['简短回答','优先给做法','','']):
                service.config.save(dict(service.config.get(),memory_enabled=i!=2))
                if style:
                    service.memory.save_style(profile,style,service.memory.style_view(profile)['updated'])
                if i==3:
                    service.account_cache.get=lambda *a,**kw:dict(corp_id='corp',user_id='other')
                service.start_action(item['id'],item['version'],'',followup='继续核对' if i else None)
                deadline=time.monotonic()+4
                while service.action_jobs and time.monotonic()<deadline:
                    time.sleep(.01)
                item=store.get(item['id'])
                self.assertEqual(item['status'],'action_done',item['error'])
                self.assertNotIn('reply_style',item['snapshot'])
                prompt=prompts[-1]
                self.assertIn(REPLY_GUIDANCE,prompt)
                data=json.loads(prompt.rsplit('\n',1)[-1])
                self.assertEqual(data['reply_style'].get('summary',''),style)
                self.assertIn('入口已更换',str(data['knowledge']))
                self.assertEqual(bool(data['discussion']),bool(i))
