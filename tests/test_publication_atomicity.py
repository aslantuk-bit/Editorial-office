import tempfile,threading,unittest
from pathlib import Path
from studio.store import Store
from studio.publication_lock import for_path
class AtomicityTests(unittest.TestCase):
 def test_material_revision_waits_for_active_provider_write(self):
  with tempfile.TemporaryDirectory() as d:
   s=Store(Path(d)/'db');m=s.create('Текст','life','Авторский текст');started=threading.Event();finished=threading.Event();errors=[]
   def edit():
    started.set()
    try:s.revise(m['id'],m['revision'],{'body':'Правка'})
    except Exception as e:errors.append(type(e).__name__)
    finally:finished.set()
   with for_path(s.path):
    thread=threading.Thread(target=edit);thread.start();self.assertTrue(started.wait(1));self.assertFalse(finished.wait(.08));self.assertEqual(s.get(m['id'])['body'],'Авторский текст')
   thread.join(2);self.assertTrue(finished.is_set());self.assertFalse(errors);self.assertEqual(s.get(m['id'])['body'],'Правка')
