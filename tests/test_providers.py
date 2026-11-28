import tempfile, unittest,json
from pathlib import Path
from studio import providers
from studio.store import Store
class MemorySecrets:
    def __init__(self): self.values={}
    def set(self,id,key): self.values[id]=key
    def get(self,id): return self.values.get(id)
    def delete(self,id): self.values.pop(id,None)
class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(providers,"Profiles"),"Provider profiles missing")
        self.tmp=tempfile.TemporaryDirectory();self.db=Store(Path(self.tmp.name)/"db");self.secrets=MemorySecrets();self.profiles=providers.Profiles(self.db,self.secrets)
    def tearDown(self):
        if hasattr(self,"tmp"): self.tmp.cleanup()
    def test_secret_does_not_enter_database_or_public_profile(self):
        p=self.profiles.save({"name":"Cloud","base_url":"https://example.com/v1","model":"m","kind":"cloud","api_key":"SECRET-ONLY-IN-KEYCHAIN"})
        self.assertTrue(p["key_present"]);self.assertNotIn("SECRET-ONLY",json.dumps(p))
        self.assertNotIn(b"SECRET-ONLY",Path(self.db.path).read_bytes())
        self.assertEqual(self.profiles.key(p['id']),"SECRET-ONLY-IN-KEYCHAIN")
    def test_profile_remembers_key_and_can_delete_it(self):
        p=self.profiles.save({"name":"Cloud","base_url":"https://example.com/v1","model":"m","kind":"cloud","api_key":"KEY"})
        self.profiles.save({**p,"api_key":""})
        self.assertTrue(self.profiles.list()[0]["key_present"])
        self.profiles.remove_key(p["id"]);self.assertFalse(self.profiles.list()[0]["key_present"])
    def test_local_profile_cannot_point_to_external_host(self):
        with self.assertRaises(ValueError): self.profiles.save({"name":"Local","base_url":"https://example.com/v1","model":"m","kind":"local"})
    def test_cloud_http_is_rejected(self):
        with self.assertRaises(ValueError): self.profiles.save({"name":"Cloud","base_url":"http://example.com/v1","model":"m","kind":"cloud"})
    def test_remembered_key_is_bound_to_endpoint(self):
        p=self.profiles.save({'name':'Cloud','base_url':'https://example.com/v1','model':'m','kind':'cloud','api_key':'TEST'})
        with self.assertRaises(ValueError):self.profiles.save({**p,'base_url':'https://other.example/v1'})
    def test_keychain_error_never_falls_back_to_database(self):
        class BrokenSecrets(MemorySecrets):
            def set(self,id,key): raise ValueError("Keychain unavailable")
        p=providers.Profiles(self.db,BrokenSecrets())
        with self.assertRaises(ValueError): p.save({"name":"Cloud","base_url":"https://example.com/v1","model":"m","kind":"cloud","api_key":"PRIVATE"})
        self.assertNotIn(b"PRIVATE",Path(self.db.path).read_bytes())

