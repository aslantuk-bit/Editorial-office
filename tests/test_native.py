import json,tempfile,unittest
from pathlib import Path
from studio.store import Store
class Secrets:
 def __init__(self):self.values={};self.fail=False
 def set(self,k,v):self.values[k]=v
 def get(self,k):return self.values.get(k)
 def delete(self,k):
  if self.fail:raise ValueError('locked')
  self.values.pop(k,None)
class NativeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.secrets=Secrets()
 def tearDown(self):self.tmp.cleanup()
 def connection(self):
  from studio.native import NativeConnections
  return NativeConnections(self.store,self.secrets)
 def test_key_rotation_is_local_private_and_changes_consent(self):
  c=self.connection();a=c.save({'platform':'telegram','name':'Канал','target':'@test_channel','token':'123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi'})
  account=a['accounts'][0];before=a['revision']
  self.assertFalse(a['configured']);self.assertNotIn('ABCDEFGHIJKLMNOPQRSTUVWXYZ',json.dumps(a))
  self.assertNotIn('ABCDEFGHIJKLMNOPQRSTUVWXYZ',self.store.setting('native_accounts',{}).__repr__())
  b=c.save({'id':account['id'],'platform':'telegram','name':'Канал','target':'@test_channel','token':'123456:ZYXWVUTSRQPONMLKJIHGFEDCBAabcdefghi','revision':before})
  self.assertNotEqual(before,b['revision']);self.assertEqual(len(self.secrets.values),1)
  with self.assertRaises(ValueError):c.client(expected_revision=before)
  self.secrets.fail=True;c.remove_key(account['id']);self.assertFalse(c.public()['accounts'][0]['key_present']);self.assertTrue(c.public().get('warning'))
  self.secrets.fail=False;c.cleanup();self.assertFalse(self.secrets.values)
 def test_telegram_verifies_bot_admin_and_exact_target_before_writing(self):
  from studio.native import NativeClient
  from studio.delivery import DeliveryUnknown,DeliveryRejected
  calls=[]
  def transport(host,path,token,payload=None,write=False):
   calls.append((host,path,payload,write))
   if path.endswith('getMe'):return {'ok':True,'result':{'id':123,'is_bot':True}}
   if path.endswith('getChat'):return {'ok':True,'result':{'id':-100123,'type':'channel','title':'Канал'}}
   if path.endswith('getChatMember'):return {'ok':True,'result':{'status':'administrator','can_post_messages':True,'user':{'id':123}}}
   return {'ok':True,'result':{'message_id':9,'chat':{'id':-100123}}}
  c=NativeClient([{'id':'a','platform':'telegram','target':'-100123','verified':True,'token':'123:abc'}],transport=transport)
  r=c.create_post('a','telegram','Оқу мәтіні')
  self.assertEqual(r['post_id'],'9');self.assertEqual(calls[-1][2]['text'],'Оқу мәтіні');self.assertTrue(calls[-1][3]);self.assertEqual({x[0] for x in calls},{'api.telegram.org'})
  def wrong(*args,**kwargs):return {'ok':True,'result':{'message_id':9,'chat':{'id':-100999}}}
  c._send=wrong
  with self.assertRaises((DeliveryRejected,DeliveryUnknown)):c.create_post('a','telegram','Text')
 def test_facebook_and_linkedin_direct_payloads_and_limits(self):
  from studio.native import NativeClient
  from studio.delivery import DeliveryRejected
  calls=[]
  def transport(host,path,token,payload=None,write=False):
   calls.append((host,path,payload,write))
   if host=='graph.facebook.com':return {'id':'42_9'} if write else {'id':'42','name':'Page','category':'Legal'}
   return {'id':'urn:li:share:9'} if write else {'sub':'abc','name':'Author'}
  accounts=[{'id':'f','platform':'facebook','target':'42','verified':True,'token':'secret'},{'id':'l','platform':'linkedin','target':'urn:li:person:abc','verified':True,'token':'secret'}]
  c=NativeClient(accounts,transport=transport)
  self.assertEqual(c.create_post('f','facebook','Текст')['post_id'],'42_9')
  self.assertEqual(calls[-1][2],{'message':'Текст'})
  self.assertEqual(c.create_post('l','linkedin','Қазақша')['post_id'],'urn:li:share:9')
  self.assertEqual(calls[-1][2]['author'],'urn:li:person:abc')
  self.assertEqual(calls[-1][2]['commentary'],'Қазақша')
  with self.assertRaises(DeliveryRejected):c.create_post('l','facebook','wrong')
  with self.assertRaises(DeliveryRejected):c.create_post('l','linkedin','x'*3001)
 def test_testing_connection_cannot_overwrite_newer_settings(self):
  c=self.connection();state=c.save({'platform':'linkedin','name':'Author','target':'urn:li:person:abc','token':'secret'})
  from unittest.mock import patch
  id=state['accounts'][0]['id']
  def verify(client,account):
   c.save({'id':id,'platform':'linkedin','name':'Changed','target':'urn:li:person:abc','token':'newsecret'})
   return {'target':'urn:li:person:abc','remote_name':'Author'}
  with patch('studio.native.NativeClient.verify',verify):
   with self.assertRaises(ValueError):c.test(id,state['revision'])
  self.assertFalse(c.public()['accounts'][0]['verified'])
 def test_app_has_native_routes_and_no_active_postiz(self):
  from studio.server import Application
  app=Application(self.store)
  try:
   self.assertFalse(hasattr(app,'postiz'))
   self.assertEqual(app.dispatch('GET','/api/accounts',{})[0],200)
   self.assertEqual(app.dispatch('GET','/api/postiz',{})[0],410)
   self.assertEqual(app.dispatch('POST','/api/accounts',{'platform':'telegram','name':'Канал','target':'https://evil.test/','token':'secret'})[0],422)
  finally:app.executor.shutdown();app.research_executor.shutdown()
 def test_rotation_during_verification_prevents_write(self):
  c=self.connection();saved=c.save({'platform':'linkedin','name':'Me','target':'urn:li:person:abc','token':'old'})
  id=saved['accounts'][0]['id']
  from unittest.mock import patch
  with patch('studio.native.NativeClient.verify',return_value={'target':'urn:li:person:abc','remote_name':'Me'}):saved=c.test(id,saved['revision'])
  client=c.client(saved['revision']);writes=[]
  def send(host,path,token,payload,write):
   if not write:
    c.remove_key(id);return {'sub':'abc'}
   writes.append(True);return {'id':'urn:li:share:1'}
  client._send=send
  from studio.delivery import DeliveryRejected
  with self.assertRaises(DeliveryRejected):client.create_post(id,'linkedin','text')
  self.assertFalse(writes)
 def test_malformed_readonly_verification_is_rejected(self):
  from studio.native import NativeClient
  from studio.delivery import DeliveryRejected
  c=NativeClient([{'id':'a','platform':'telegram','target':'-100123456','verified':True,'token':'123:abc'}],transport=lambda *a,**kw:{'ok':True,'result':None})
  with self.assertRaises(DeliveryRejected):c.create_post('a','telegram','Text')
