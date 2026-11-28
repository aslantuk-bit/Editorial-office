import io,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from studio import providers,server
from studio.store import Store
from tests.test_providers import MemorySecrets
class SecurityRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Store(Path(self.tmp.name)/'db');self.secrets=MemorySecrets();self.profiles=providers.Profiles(self.db,self.secrets)
    def tearDown(self):self.tmp.cleanup()
    def test_profile_copy_does_not_share_keychain_account(self):
        p=self.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'m','api_key':'OLD-KEY'})
        second=Store(Path(self.tmp.name)/'other'/'db')
        second.set_setting('providers',self.db.setting('providers'))
        other=providers.Profiles(second,self.secrets)
        self.assertFalse(other.list()[0]['key_present'])
        self.assertIsNone(other.key(p['id']))
    def test_destination_and_key_are_an_immutable_job_snapshot(self):
        p=self.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'m','api_key':'OLD-KEY'})
        self.assertTrue(hasattr(self.profiles,'snapshot'),'Atomic provider snapshot missing')
        cfg,key=self.profiles.snapshot(p['id'])
        self.profiles.save({**p,'base_url':'https://other.example/v1','api_key':'NEW-KEY'})
        self.assertEqual((cfg['base_url'],key),('https://example.com/v1','OLD-KEY'))
    def test_cookie_from_another_loopback_port_is_not_a_capability(self):
        app=server.Application(self.db);self.db.create('Тема','life')
        handler=object.__new__(server.make_handler(app))
        handler.server=SimpleNamespace(server_port=6420);handler.command='GET';handler.path='/api/materials'
        handler.headers={'Host':'127.0.0.1:6420','Cookie':'editorial_session='+app.auth_token}
        results=[];handler.send=lambda status,*args,**kwargs:results.append(status)
        handler.handle_request()
        self.assertEqual(results[-1],401)
        handler.headers['X-Editorial-Session']=app.auth_token
        handler.handle_request();self.assertEqual(results[-1],200)
        app.executor.shutdown(wait=False)
    def test_session_does_not_set_host_wide_cookie(self):
        app=server.Application(self.db);handler=object.__new__(server.make_handler(app))
        data=json.dumps({'token':app.auth_token}).encode()
        handler.server=SimpleNamespace(server_port=6420);handler.command='POST';handler.path='/api/session'
        handler.headers={'Host':'127.0.0.1:6420','Content-Type':'application/json','Content-Length':str(len(data))}
        handler.rfile=io.BytesIO(data)
        results=[];handler.send=lambda status,*args,**kwargs:results.append((status,kwargs))
        handler.handle_request()
        self.assertEqual(results[-1][0],200);self.assertFalse(results[-1][1].get('cookie'))
        app.executor.shutdown(wait=False)
    def test_failed_second_start_does_not_replace_running_launch_token(self):
        path=Path(self.tmp.name)/'session.key';path.write_text('OWNER-TOKEN')
        with patch.object(server,'ThreadingHTTPServer',side_effect=OSError('port busy')):
            with self.assertRaises(OSError):server.serve(self.db)
        self.assertEqual(path.read_text(),'OWNER-TOKEN')

