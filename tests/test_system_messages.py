import tempfile
import unittest
from pathlib import Path
from assistant_app.system_messages import system_message_category
from assistant_app.service import Service
from assistant_app.dingtalk import parse_event

class SystemMessageTests(unittest.TestCase):
    def message(self,text,**values):
        return dict(dict(key='test',kind='private',target='any-id',sender_id='any-id',sender='任意名称',text=text,source='live'),**values)

    def test_call_summary_templates_do_not_depend_on_sender(self):
        for text,category in [('未接来电：张三,李四02','missed_calls'),('最近通话：张三、QA-李四','recent_calls')]:
            self.assertEqual(system_message_category(self.message(text)),category)
            self.assertEqual(system_message_category(self.message(text,sender='改过名字')),category)

    def test_human_discussion_and_group_messages_are_kept(self):
        for text in ['请查看未接来电：张三','最近通话接口异常，怎么处理？','未接来电：张三，请回拨。','最近通话：张三\n需要处理吗？','未接来电：']:
            self.assertIsNone(system_message_category(self.message(text)))
        self.assertIsNone(system_message_category(self.message('未接来电：张三,李四',kind='group')))
        self.assertIsNone(system_message_category(self.message('未接来电：张三,李四',source='sample')))

    def test_parser_receive_and_existing_reminders(self):
        raw=dict(type='user_im_message_receive_o2o_all',message_id='x',sender='任意名称',sender_open_dingtalk_id='peer',content='未接来电：张三,李四')
        self.assertIsNone(parse_event(raw))
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            service.receive(self.message('最近通话：张三、李四'),'corp:me','self')
            self.assertEqual(service.store.list(),[])
            old=service.store.ingest(self.message('最近通话：张三、李四'))
            service.store.update(old['id'],{'queued'},{'status':'review','draft':'收到。'})
            human=service.store.ingest(self.message('请帮忙看一下最近通话接口',key='human'))
            service.dismiss_system_events()
            self.assertEqual(service.store.get(old['id'])['status'],'dismissed')
            self.assertEqual(service.store.get(human['id'])['status'],'queued')
            self.assertEqual(service.activity()['total'],1)
            service.stop()
