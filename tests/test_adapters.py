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

    def test_at_listener_and_each_configured_contact(self):
        specs = consume_specs({'listen_at': True, 'contacts': [{'user_id': '42', 'name': '同事'}], 'profile': ''})
        self.assertEqual(len(specs), 2)
        self.assertIn('user_im_message_receive_at', specs[0][1])
        self.assertIn('42', specs[1][1])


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
