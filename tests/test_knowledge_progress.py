import unittest
from assistant_app.knowledge_progress import ProgressMeter

class ProgressTests(unittest.TestCase):
 def setUp(self):self.now=0;self.m=ProgressMeter(lambda:self.now)
 def tick(self,count,seconds=15):self.now+=seconds;self.m.record('x',count)
 def test_unknown_total_never_has_eta(self):
  self.m.reset('x',0);self.tick(100);self.tick(200)
  p=self.m.view('x',200);self.assertIsNone(p['eta_seconds']);self.assertIsNone(p['percent']);self.assertEqual(p['rate_per_minute'],400)
 def test_known_total_eta_pause_and_incremental_total(self):
  self.m.reset('x',0);self.tick(100);self.assertIsNone(self.m.view('x',100,1000)['eta_seconds']);self.tick(200)
  self.assertEqual(self.m.view('x',200,1000)['eta_seconds'],120)
  self.assertEqual(self.m.view('x',200,1200)['eta_seconds'],150)
  self.assertIsNone(self.m.view('x',200,1000,running=False)['eta_seconds'])
  self.m.reset('x',200);self.assertIsNone(self.m.view('x',200,1000)['eta_seconds'])
 def test_restart_stall_and_completion(self):
  self.m.reset('x',0);self.tick(100);self.tick(200);self.now+=301
  self.assertIsNone(self.m.view('x',200,1000)['eta_seconds']);self.tick(300)
  self.assertIsNone(self.m.view('x',300,1000)['eta_seconds'])
  self.assertEqual(self.m.view('x',0,0,complete=True)['percent'],100)
  self.assertEqual(self.m.view('x',200,200,complete=True)['eta_seconds'],0)
