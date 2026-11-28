import tempfile,unittest
from studio.lifecycle import WorkspaceLock
class LifecycleTests(unittest.TestCase):
 def test_second_instance_cannot_recover_live_delivery_in_same_database(self):
  with tempfile.TemporaryDirectory() as d:
   with WorkspaceLock(d):
    with self.assertRaisesRegex(ValueError,'уже открыта'):
     with WorkspaceLock(d):pass
   with WorkspaceLock(d):pass

 def test_server_holds_workspace_until_active_model_job_finishes(self):
  import threading
  from concurrent.futures import ThreadPoolExecutor
  from pathlib import Path
  from types import SimpleNamespace
  from unittest.mock import patch
  from studio import server
  with tempfile.TemporaryDirectory() as directory:
   entered=threading.Event();release=threading.Event();closed=threading.Event();errors=[]
   executor=ThreadPoolExecutor(max_workers=1);executor.submit(lambda:release.wait(4))
   app=SimpleNamespace(auth_token='synthetic-local-session',executor=executor,
     distribution=SimpleNamespace(recover=lambda:None),scheduler=SimpleNamespace(start=lambda:None,stop=lambda:None))
   class HTTP:
    def __init__(self,*args):pass
    def serve_forever(self):entered.set();raise KeyboardInterrupt
    def server_close(self):pass
   def run():
    try:
     with patch.object(server,'Application',return_value=app),patch.object(server,'ThreadingHTTPServer',HTTP):server.serve(SimpleNamespace(path=str(Path(directory)/'db')))
    except KeyboardInterrupt:pass
    except BaseException as error:errors.append(error)
    finally:closed.set()
   thread=threading.Thread(target=run);thread.start()
   try:
    self.assertTrue(entered.wait(2));self.assertFalse(closed.wait(.05))
    with self.assertRaises(ValueError):
     with WorkspaceLock(directory):pass
   finally:release.set();thread.join(3);executor.shutdown(wait=True)
   self.assertFalse(errors);self.assertTrue(closed.is_set())
   with WorkspaceLock(directory):pass
