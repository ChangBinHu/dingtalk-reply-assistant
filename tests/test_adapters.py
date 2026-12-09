import json
import tempfile
import unittest
from pathlib import Path

from assistant_app.dingtalk import Listener, parse_event, send_args, consume_specs
from assistant_app.analysis import choose_project, collect_evidence


def event(kind='user_im_message_receive_at', **body):
    return dict(event_type=kind, event_id='evt1', data=json.dumps({
        'payload': {'body': dict(openMessageId='msg1', openConversationId='cid1',
                                 sender='同事', senderOpenDingTalkId='sender1',
                                 content='Crushie 故事会话隐藏', **body)},
        'subject': {'isSelfLoop': False}}))


class EventTests(unittest.TestCase):
    def test_sender_identity_survives_flattened_events(self):
        raw=parse_event(event())
        self.assertEqual(raw['sender_id'],'sender1')
        flat=parse_event(dict(type='user_im_message_receive_o2o_all',message_id='msg1',sender_open_dingtalk_id='self',sender='本人',content='本人发送'))
        self.assertEqual(flat['sender_id'],'self')

    def test_all_private_mode_uses_one_targetless_subscription(self):
        specs=consume_specs({'listen_at':True,'private_mode':'all','contacts':[{'user_id':'42','name':'旧联系人'}]})
        self.assertEqual(len(specs),3)
        self.assertIn('user_im_message_receive_o2o_all',specs[-1][1])
        self.assertNotIn('--user',specs[-1][1])
        self.assertIn('--flatten',specs[-1][1])

    def test_private_off_creates_no_private_subscription(self):
        specs=consume_specs({'listen_at':True,'private_mode':'off','contacts':[{'user_id':'42','name':'旧联系人'}]})
        self.assertEqual(len(specs),2)

    def test_all_private_raw_and_flat_event_have_same_target_and_key(self):
        raw=parse_event(event('user_im_message_receive_o2o_all'))
        flat=parse_event(dict(type='user_im_message_receive_o2o_all',message_id='msg1',
                              conversation_id='cid1',sender='同事',sender_open_dingtalk_id='sender1',
                              content='Crushie 故事会话隐藏',event_id='evt1'))
        self.assertIsNotNone(raw)
        self.assertEqual(raw,flat)
        self.assertEqual(flat['target'],'sender1')
        self.assertEqual(flat['kind'],'private')

    def test_flat_group_uses_conversation_not_sender(self):
        msg=parse_event(dict(type='user_im_message_receive_at',message_id='msg1',
                             conversation_id='cid1',sender='同事',sender_open_dingtalk_id='sender1',content='问题'))
        self.assertEqual(msg['kind'],'group')
        self.assertEqual(msg['target'],'cid1')

    def test_all_group_messages_are_not_accidentally_enabled(self):
        self.assertIsNone(parse_event(event('user_im_message_receive_group_all')))

    def test_at_all_group_is_filtered_and_deduplicates_with_direct_mention(self):
        raw=event('user_im_message_receive_group_all')
        data=json.loads(raw['data'])
        data['payload']['body']['content']='请关注技术问题 @所有人 '
        raw['data']=json.dumps(data)
        msg=parse_event(raw)
        self.assertIsNotNone(msg)
        self.assertEqual(msg['kind'],'group')
        self.assertEqual(msg['target'],'cid1')
        direct=dict(raw,event_type='user_im_message_receive_at')
        self.assertEqual(msg['key'],parse_event(direct)['key'])
        flat=dict(type='user_im_message_receive_group_all',message_id='msg1',conversation_id='cid1',
                  sender='同事',sender_open_dingtalk_id='sender1',content='请关注技术问题 @所有人 ')
        self.assertEqual(parse_event(flat),msg)
        flat['content']='普通消息'
        flat['quoted_message']={'content':'历史 @所有人'}
        self.assertIsNone(parse_event(flat))

    def test_at_all_subscription_is_keyword_filtered(self):
        specs=consume_specs({'listen_at':True,'private_mode':'off'})
        args=next(args for _,args in specs if 'user_im_message_receive_group_all' in args)
        self.assertEqual(args[args.index('--query')+1], '@所有人')
        self.assertEqual(consume_specs({'listen_at':False,'private_mode':'off'}),[])

    def test_stream_process_is_received_and_stopped_gracefully(self):
        import sys
        import threading
        received = []
        done = threading.Event()
        code = "import sys,time; print('[event] ready',file=sys.stderr,flush=True); print("+repr(json.dumps(event()))+",flush=True); time.sleep(30)"
        def callback(msg):
            received.append(msg)
            done.set()
        listener = Listener('fake', [sys.executable, '-c', code], callback)
        listener.start()
        try:
            self.assertTrue(done.wait(3))
            self.assertEqual(received[0]['target'], 'cid1')
        finally:
            listener.stop()
        self.assertFalse(listener.thread.is_alive())
        self.assertEqual(listener.state, 'stopped')

    def test_group_event_has_exact_reply_destination(self):
        msg = parse_event(event())
        self.assertEqual(msg['target'], 'cid1')
        self.assertEqual(msg['kind'], 'group')

    def test_o2o_reply_uses_sender_not_group_conversation(self):
        msg = parse_event(event('user_im_message_receive_o2o'))
        self.assertEqual(msg['target'], 'sender1')
        self.assertEqual(msg['kind'], 'private')

    def test_self_loop_and_unknown_events_are_ignored(self):
        raw = event()
        payload = json.loads(raw['data'])
        payload['subject']['isSelfLoop'] = True
        raw['data'] = json.dumps(payload)
        self.assertIsNone(parse_event(raw))
        self.assertIsNone(parse_event(event('unrecognized')))

    def test_missing_target_is_rejected(self):
        raw = event()
        payload = json.loads(raw['data'])
        del payload['payload']['body']['openConversationId']
        raw['data'] = json.dumps(payload)
        with self.assertRaises(ValueError):
            parse_event(raw)

    def test_send_uses_argv_and_stable_uuid(self):
        task = dict(kind='private', target='sender1', draft='$(touch /tmp/bad)\n你好', send_uuid='stable')
        args = send_args(task, '')
        self.assertEqual(args[args.index('--text')+1], task['draft'])
        self.assertIn('--open-dingtalk-id', args)
        self.assertEqual(args[args.index('--uuid')+1], 'stable')

    def test_send_requires_delivery_receipt_and_matching_key(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from assistant_app.dingtalk import send_message
        task = dict(kind='private', target='sender1', draft='回复', send_uuid='stable', profile='')
        receipt = dict(deliveryStatus='delivered', openMessageId='message1', idempotencyKey='stable')
        for payload, valid in [(receipt, True), ({'ok': True, 'outcome': 'success', 'data': receipt}, True),
                               ({'ok': False, 'outcome': 'failure', 'data': receipt}, False),
                               ({'success': True}, False),
                               (dict(receipt, deliveryStatus='unknown'), False),
                               (dict(receipt, idempotencyKey='other'), False)]:
            with self.subTest(payload=payload), patch('assistant_app.dingtalk.subprocess.run',
                    return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload))):
                if valid:
                    self.assertTrue(json.loads(send_message(task))['success'])
                else:
                    with self.assertRaises(RuntimeError):
                        send_message(task)
        args = send_args(task, '')
        self.assertIn('+messages-send', args)
        self.assertIn('--wait-delivery', args)

    def test_failed_subscription_stops_before_ready(self):
        import sys
        listener = Listener('failed', [sys.executable, '-c', 'raise SystemExit(5)'], lambda _: None)
        listener.start()
        listener.thread.join(3)
        self.assertFalse(listener.thread.is_alive())
        self.assertEqual(listener.state, 'error')

    def test_at_listener_and_each_configured_contact(self):
        specs = consume_specs({'listen_at': True, 'contacts': [{'user_id': '42', 'name': '同事'}], 'profile': ''})
        self.assertEqual(len(specs), 3)
        self.assertIn('user_im_message_receive_at', specs[0][1])
        self.assertIn('42', specs[-1][1])


class RetrievalTests(unittest.TestCase):
    def test_go_short_assignment_and_quoted_keys_are_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'chat.go').write_text('package chat\napiKey := "FAKE_SECRET_GO"\nvar config = map[string]string{"password": "FAKE_SECRET_MAP"}\n')
            evidence=json.dumps(collect_evidence(tmp, ['chat']))
            self.assertNotIn('FAKE_SECRET_GO', evidence)
            self.assertNotIn('FAKE_SECRET_MAP', evidence)

    def test_nearby_snippets_do_not_omit_lines_between_conditions(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines=['story']+['filler']*60+['critical condition']+['filler']*22+['version']
            Path(tmp, 'list.go').write_text('\n'.join(lines))
            evidence=collect_evidence(tmp, ['story', 'version'])
            self.assertIn('critical condition', '\n'.join(x['code'] for x in evidence))

    def test_common_project_imports_and_docs_do_not_displace_business_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(20):
                (root/f'noise{i}.md').write_text('聊天列表 客户端版本 Crushie '*20)
            (root/'chat_list.go').write_text('package chat\n// 聊天列表\nfunc List() {\n if vc < Vcname230 {\n  exclude(ChatResourceTypeStory)\n }\n}\n')
            evidence = collect_evidence(root, ['聊天列表', '故事会话', '客户端版本', 'story_id', 'app_version', 'conversation'])
            self.assertEqual(evidence[0]['path'], 'chat_list.go')
            self.assertIn('Vcname230', evidence[0]['code'])

    def test_ambiguous_project_does_not_choose_first(self):
        projects = [dict(id='a', name='A', keywords=['聊天']), dict(id='b', name='B', keywords=['聊天'])]
        self.assertIsNone(choose_project('聊天出错', projects))
        self.assertEqual(choose_project('B 聊天出错', projects)['id'], 'b')

    def test_evidence_cannot_escape_repo_or_include_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'repo'
            root.mkdir()
            (root / 'chat.go').write_text('package chat\n// story visibility\nfunc StoryVisible() bool { return false }\n')
            (root / '.env').write_text('story secret password')
            (root / 'conf').mkdir()
            (root / 'conf' / 'api.yaml').write_text('story secret password')
            outside = Path(tmp) / 'secret.go'
            outside.write_text('story outside credential')
            (root / 'escape.go').symlink_to(outside)
            result = collect_evidence(root, ['story'])
            text = json.dumps(result)
            self.assertIn('StoryVisible', text)
            self.assertNotIn('password', text)
            self.assertNotIn('outside credential', text)


if __name__ == '__main__':
    unittest.main()
