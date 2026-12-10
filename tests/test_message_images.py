import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.message_images import message_images

class ImageTests(unittest.TestCase):
 def task(self):return dict(source='live',profile='p',kind='group',target='c',event_key='p:c:m',text='看图')
 def data(self):return dict(complete=True,messagesComplete=True,messages=[dict(messageId='m',conversationId='c',messageType='richText',resourceRefs=[dict(type='mediaId',resourceIdType='mediaId',resourceId='r')])])
 def test_download_and_cleanup(self):
  paths=[]
  def download(args,root):
   p=Path(args[args.index('--output')+1]);p.write_bytes(b'\x89PNG\r\n\x1a\n'+b'0'*30)
  with patch('assistant_app.message_images.details',return_value=self.data()),patch('assistant_app.message_images.download',side_effect=download):
   with message_images(self.task()) as (images,state):
    paths=images;self.assertEqual(len(images),1);self.assertTrue(Path(images[0]).exists());self.assertEqual(state['status'],'ready')
  self.assertFalse(Path(paths[0]).exists())
 def test_mismatch_never_downloads(self):
  data=self.data();data['messages'][0]['conversationId']='other'
  with patch('assistant_app.message_images.details',return_value=data),patch('assistant_app.message_images.download') as run:
   with message_images(self.task()) as (images,state):self.assertEqual(images,[]);self.assertEqual(state['status'],'unavailable')
   run.assert_not_called()
 def test_partial_failure_explicit(self):
  with patch('assistant_app.message_images.details',return_value=self.data()),patch('assistant_app.message_images.download',side_effect=RuntimeError('secret error')):
   with message_images(self.task()) as (images,state):
    self.assertEqual(images,[]);self.assertEqual(state['status'],'partial');self.assertNotIn('secret',str(state))
 def test_text_and_sample_no_download(self):
  with message_images(dict(source='sample')) as (images,state):self.assertEqual(images,[])
  data=self.data();data['messages'][0]['resourceRefs']=[]
  with patch('assistant_app.message_images.details',return_value=data),patch('assistant_app.message_images.download') as run:
   with message_images(self.task()) as (images,state):self.assertEqual(state['status'],'none')
   run.assert_not_called()
 def test_count_cap_and_untrusted_file(self):
  data=self.data();data['messages'][0]['resourceRefs']=[dict(resourceIdType='mediaId',resourceId=str(i)) for i in range(6)]
  def download(args,root):Path(args[args.index('--output')+1]).write_bytes(b'not an image')
  with patch('assistant_app.message_images.details',return_value=data),patch('assistant_app.message_images.download',side_effect=download) as run:
   with message_images(self.task()) as (images,state):
    self.assertEqual(images,[]);self.assertEqual(state['status'],'partial');self.assertEqual(state['total'],6)
   self.assertEqual(run.call_count,4)
 def test_analyzer_passes_images_and_records_status(self):
  from contextlib import contextmanager
  from assistant_app.analysis import Analyzer
  @contextmanager
  def prepared(task):
   with tempfile.TemporaryDirectory() as root:
    p=Path(root)/'test.png';p.write_bytes(b'png');yield [str(p)],dict(status='ready',count=1,note='已提供1张')
  class Model:
   def complete(self,prompt,schema):
    if 'project_id' in schema['properties']:return dict(intent='question',project_id='',confidence=0,keywords=[])
    return dict(summary='看图',analysis='图片分析',reply='回复',uncertainties=[],evidence=[])
  with patch('assistant_app.analysis.message_images',prepared),patch('assistant_app.analysis.Codex',return_value=Model()) as model:
   result=Analyzer().analyze(dict(project_id='',text='看图'),dict(projects=[]),[])
   self.assertEqual(len(model.call_args.kwargs['images']),1)
   self.assertEqual(result[2]['images']['count'],1)
