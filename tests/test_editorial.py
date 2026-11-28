import tempfile,unittest
from pathlib import Path
from studio.store import Store
from studio.editorial import validate_policy,balance,dashboard
class EditorialTests(unittest.TestCase):
 def test_policy_bounds_are_not_silent_truncation(self):
  for p in ({'instructions':'x'*4001},{'excluded_topics':[{}]},{'unknown':True}):
   with self.subTest(p=list(p)),self.assertRaises(ValueError):validate_policy(p)
 def test_balance_distinguishes_prepared_and_approved(self):
  with tempfile.TemporaryDirectory() as d:
   s=Store(Path(d)/'db');m=s.create('Новая тема','life','Текст')
   b=balance(s);self.assertEqual(b['prepared']['life'],1);self.assertEqual(b['approved']['life'],0);self.assertEqual(b['published']['life'],0)
   s.save_result(m['id'],m['revision'],{}, {'status':'ready_for_review','findings':[]});s.review(m['id'],2,'approve')
   self.assertEqual(dashboard(s)['counts']['approved'],1)
