import time,unittest,threading,signal
from unittest.mock import patch,Mock
from assistant_app import analysis as a,local_codex as local

class Preference(unittest.TestCase):
    def test_discovery(self):
        with patch.object(local,'candidates',return_value=['desktop','system']), patch.object(local,'version',side_effect=['0.178.0-alpha.5','0.154.0']):
            self.assertEqual(local.command(),'desktop')
        with patch.object(local,'candidates',return_value=['desktop','system']), patch.object(local,'version',side_effect=['','0.154.0']):
            self.assertEqual(local.command(),'system')

    def test_budget_inherits(self):
        with patch.object(local,'inference_defaults',return_value=('my-default','priority')),patch.object(a.Codex,'_complete',return_value={}):
            with a.model_budget(10,'测试'):
                m=a.Codex()
                m.complete('test',{})
                self.assertEqual((m._model_override,m._tier),('my-default','priority'))

    def test_queue(self):
        gate=a.InferenceGate()
        gate.active=gate.limit
        m=a.Codex()
        m.routing=True
        m.routing_seconds=.5
        m.deadline=time.monotonic()+.5
        with patch.object(a,'_CODEX_SLOTS',gate),patch.object(m,'_complete',return_value={}):
            threading.Timer(.12,gate.release,args=('ok',)).start()
            with a.model_budget(.6,'test',queue_seconds=.5):
                m.complete('test',{})
                self.assertGreater(a.remaining(1),.51)
                self.assertGreater(m.deadline-time.monotonic(),.43)

    def test_cancel(self):
        m=a.Codex()
        m.process=Mock(pid=42)
        m.process.poll.return_value=None
        with patch.object(a.os,'killpg',side_effect=PermissionError):
            m.cancel()
        m.process.send_signal.assert_called_once_with(signal.SIGTERM)

    def test_single_network_retry(self):
        m=a.Codex()
        with patch.object(m,'_complete',side_effect=[a.TransientCodexError('连接中断'),{}]) as call,patch.object(m.cancelled,'wait',return_value=False):
            with a.model_budget(100,'test'):
                self.assertEqual(m.complete('test',{}),{})
            self.assertEqual(call.call_count,2)
            m.tool_started.set()
            call.side_effect=a.TransientCodexError('中断')
            with self.assertRaises(a.TransientCodexError):m.complete('test',{})
            self.assertEqual(call.call_count,3)

    def test_fallback_and_status(self):
        with patch.object(local,'candidates',return_value=[]),patch('assistant_app.runtime.codex_command',return_value='/bundle'),patch.object(local,'inference_defaults',return_value=('desktop','priority')),patch.object(a.Codex,'_complete',side_effect=[a.IncompatiblePreference('当前模型不可用'),{}]):
            m=a.Codex()
            m.complete('test',{})
            status=a.inference_status('')
            self.assertEqual(status['path'],'/bundle')
            self.assertEqual(status['last']['model'],'')
            self.assertTrue(status['last']['fallback'])
            with self.assertRaises(ValueError):local.command()

    def test_tier_only_rejection(self):
        with patch.object(local,'inference_defaults',return_value=('tier-check','priority')),patch.object(a.Codex,'_complete',side_effect=[a.codex_failure('unsupported service_tier'),{}]):
            m=a.Codex()
            m.complete('test',{})
            self.assertEqual(m._model_override,'tier-check')
            self.assertEqual(m._tier,'')

class SharedSubscription(unittest.TestCase):
    def test_one_private_subscription(self):
        import tempfile,json
        from pathlib import Path
        from assistant_app.service import Service,PRIVATE_ALL
        from tests.test_adapters import event
        with tempfile.TemporaryDirectory() as d:
            s=Service(Path(d))
            s.listen_enabled=True
            s.config.save(dict(s.config.get(),knowledge_enabled=True,private_mode='all'))
            with patch('assistant_app.service.Listener.start'),patch('assistant_app.service.identity',return_value=dict(corp_id='org',user_id='me')),patch('assistant_app.service.own_open_id',return_value='own'),patch.object(s,'receive') as inbox,patch.object(s,'receive_knowledge') as knowledge:
                s.restart_listeners()
                s.manager.join(3)
                subscriptions=[x for x in s.listeners if PRIVATE_ALL in x.args]
                self.assertEqual(len(subscriptions),1)
                listener=subscriptions[0]
                self.assertNotIn('--flatten',listener.args)
                raw=event(PRIVATE_ALL)
                listener.on_message(listener.parser(raw))
                self.assertEqual(inbox.call_args.args[0]['target'],'sender1')
                self.assertEqual(knowledge.call_args.args[0]['target'],'cid1')
                raw['data']=json.loads(raw['data'])
                raw['data']['subject']['isSelfLoop']=True
                listener.on_message(listener.parser(raw))
                self.assertEqual(inbox.call_count,1)
                self.assertEqual(knowledge.call_count,2)
