import tempfile,unittest
from pathlib import Path
from assistant_app.memory import Memory
from assistant_app.style_history import StyleHistory, eligible

class StyleHistoryTests(unittest.TestCase):
 def test_filter_self_secret_ai(self):
  base=dict(sender_id='me',key='1',target='c',text='先检查配置，再确认日志。')
  self.assertTrue(eligible(base,'me',set()))
  for changes in [dict(sender_id='other'),dict(text='password: "abc"'),dict(ai=True),dict(text=''),dict(forwarded=True)]:
   self.assertFalse(eligible(dict(base,**changes),'me',set()))
  self.assertFalse(eligible(base,'me',{base['text']}))
 def test_retry_checkpoint_cap_and_isolation(self):
  with tempfile.TemporaryDirectory() as root:
   m=Memory(Path(root)/'m.db');calls=[];fail=[True]
   def reader(p,start,end,cursor,uid):
    calls.append(cursor)
    if cursor=='next' and fail[0]:raise RuntimeError('private diagnostic')
    startid=0 if cursor=='0' else 30
    return dict(messages=[dict(key=str(i),target='c',sender_id='me',text=f'第{i}种情况先确认配置后再检查。',kind='group',timestamp='2026-12-01 00:00:00') for i in range(startid,startid+30)],has_more=cursor=='0',cursor='next')
   h=StyleHistory(m,reader=reader);done=[]
   h.start('p','u','me','2026-11-10',lambda:True,lambda:done.append(1),set());h.thread.join()
   self.assertEqual(h.view('p')['status'],'failed');self.assertNotIn('private',h.view('p')['error'])
   fail[0]=False;h.start('p','u','me','2026-11-10',lambda:True,lambda:done.append(1),set(),resume=True);h.thread.join()
   self.assertEqual(calls,['0','next','next']);self.assertEqual(h.view('p')['accepted'],60)
   self.assertEqual(done,[1]);self.assertEqual(m.context(dict(profile='p',kind='group',target='c',text=''))['examples'],[])
   self.assertEqual(m.style_input('other')[1],[])
 def test_clear_during_read_does_not_resurrect(self):
  with tempfile.TemporaryDirectory() as root:
   m=Memory(Path(root)/'m.db');h=None
   def reader(*args):
    h.clear();return dict(messages=[dict(key='1',target='c',sender_id='me',text='检查参数再试。',kind='private')],has_more=False,cursor='')
   h=StyleHistory(m,reader=reader)
   h.start('p','u','me','2026-11-10',lambda:True,lambda:None,set());h.thread.join()
   self.assertEqual(m.style_input('p')[1],[])
 def test_cap_and_account_switch(self):
  with tempfile.TemporaryDirectory() as root:
   m=Memory(Path(root)/'m.db');allowed=[True]
   def reader(p,s,e,c,u):
    n=int(c);return dict(messages=[dict(key=str(i),target='c',sender_id='me',text=f'配置{i}先检查再处理。',kind='private',timestamp='2026-12-01 00:00:00') for i in range(n,n+30)],has_more=True,cursor=str(n+30))
   h=StyleHistory(m,reader);h.start('p','u','me','2026-11-10',lambda:allowed[0],lambda:None,set());h.thread.join()
   self.assertEqual(h.view('p')['accepted'],100);self.assertEqual(len(m.style_input('p')[1]),100)
   m.clear();allowed[0]=False
   h.start('p','u','me','2026-11-10',lambda:allowed[0],lambda:None,set());h.thread.join()
   self.assertEqual(m.style_input('p')[1],[])
