import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from assistant_app.knowledge_retrieval import combined, budget, bounded_row, encoded_size

class KnowledgeBudgetTests(unittest.TestCase):
    def row(self,i,body=None):
        return dict(id=str(i),message_id=str(i),target='c',kind='private',sender='同事',timestamp=f'2026-12-{i+1:02}',body=body or f'退款规则第{i}项：订单需要核查。')

    def retrieve(self,rows,complex_question=False,topics=()):
        kb=SimpleNamespace(topics=SimpleNamespace(context=lambda *a,**kw:list(topics)),db=lambda:nullcontext(None))
        with patch('assistant_app.knowledge_retrieval.candidates',return_value=rows):
            return combined(kb,'account','退款规则',complex_question=complex_question)

    def test_default_and_complex_caps(self):
        rows=[self.row(i) for i in range(14)]
        self.assertEqual(len(self.retrieve(rows)),6)
        self.assertEqual(len(self.retrieve(rows,True)),10)
        self.assertEqual(len(self.retrieve(rows,'true')),6)
        self.assertEqual(len(self.retrieve(rows[:2],True)),2)

    def test_source_and_body_duplicates_and_irrelevance(self):
        rows=[self.row(0),self.row(1,body=self.row(0)['body']),self.row(0),self.row(2,body='天气晴朗')]
        self.assertEqual(len(self.retrieve(rows)),1)

    def test_total_budget_without_truncating_raw_evidence(self):
        rows=[self.row(i,body=f'退款规则{i}：'+('证据'*4800)) for i in range(12)]
        for complex_question in (False,True):
            result=self.retrieve(rows,complex_question)
            self.assertLessEqual(encoded_size(result),budget(complex_question)['max_chars'])
            self.assertGreater(len(result),0)
            self.assertTrue(all(r['body'] in [x['body'] for x in rows] for r in result))
        self.assertEqual(len(self.retrieve([self.row(0,body='退款规则'+('长'*13000)),self.row(1)])),1)

    def test_topic_compaction_keeps_facts_and_source_metadata(self):
        source=dict(key='s',text='证据'*8000,quoted_text='其他'*8000,sender='同事',timestamp='2026-12-10')
        fact=dict(text='退款规则',evidence=[dict(message_id='s',quote='证据证据')])
        body=dict(title='退款',facts=[fact],sources=[source])
        row=dict(self.row(0),kind='topic',body=json.dumps(body,ensure_ascii=False),sources=[source])
        packed=bounded_row(row,12000)
        self.assertIsNotNone(packed)
        value=json.loads(packed['body'])
        self.assertEqual(value['facts'],[fact])
        self.assertEqual(value['sources'][0]['key'],'s')
        self.assertTrue(value['source_text_omitted'])
        self.assertIn('text',row['sources'][0])
