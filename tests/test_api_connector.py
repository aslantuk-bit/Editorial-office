import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from studio.store import Store
from studio.native import NativeConnections
from studio.delivery import DeliveryRejected,DeliveryUnknown
from tests.test_native import Secrets

class APIConnectorTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.store=Store(Path(self.tmp.name)/'db');self.c=NativeConnections(self.store,Secrets())
 def data(self,**more):return {'platform':'api','name':'Мой сайт','target':'https://publisher.example.org/wp-json/wp/v2/posts','test_url':'https://publisher.example.org/wp-json/wp/v2/users/me','auth_mode':'Basic','payload_template':{'title':'Мой материал','content':'{{text}}','status':'publish'},'response_id_path':'id','token':'author:application-password',**more}
 def test_owner_can_save_probe_and_post_to_another_api(self):
  state=self.c.save(self.data());id=state['accounts'][0]['id'];calls=[]
  def transport(url,token,auth,payload=None,write_guard=None):
   calls.append((url,token,auth,payload));return {'id':42}
  with patch('studio.api_connector.request',side_effect=transport):
   state=self.c.test(id,state['revision']);self.assertTrue(state['configured'])
   result=self.c.client(state['revision']).create_post(id,'api','Қазақша "текст"\nNew line')
  self.assertEqual(result['post_id'],'42');self.assertEqual(sum(c[-1] is not None for c in calls),1)
  self.assertEqual(calls[-1][-1]['content'],'Қазақша "текст"\nNew line');self.assertEqual(calls[-1][-1]['status'],'publish')
  self.assertNotIn('application-password',repr(state));self.assertNotIn('application-password',repr(self.store.setting('native_accounts')))
 def test_private_and_cross_origin_probe_are_rejected_before_key_saved(self):
  for changes in ({'target':'https://127.0.0.1/publish'},{'target':'http://example.org/publish'},{'test_url':'https://other.example.org/probe'},{'target':'https://example.org/publish?access_token=secret'}):
   with self.subTest(changes=changes),self.assertRaises(ValueError):self.c.save(self.data(**changes))
  self.assertFalse(self.c.secrets.values)
 def test_template_is_data_and_unknown_placeholders_are_not_secrets(self):
  for template in ({'content':'{{token}}'},{'content':'No public text'},['{{text}}']):
   with self.subTest(template=template),self.assertRaises(ValueError):self.c.save(self.data(payload_template=template))
 def test_template_change_invalidates_previous_consent(self):
  first=self.c.save(self.data());id=first['accounts'][0]['id']
  with patch('studio.api_connector.request',return_value={'id':42}):first=self.c.test(id,first['revision'])
  second=self.c.save(self.data(id=id,token='',payload_template={'content':'{{text}}','status':'draft'}))
  self.assertNotEqual(first['revision'],second['revision']);self.assertFalse(second['accounts'][0]['verified'])
  with self.assertRaises(ValueError):self.c.client(first['revision'])
 def test_missing_ack_is_unknown_after_post_and_never_retried(self):
  state=self.c.save(self.data());id=state['accounts'][0]['id'];posts=[]
  def send(url,token,auth,payload=None,write_guard=None):
   if payload is not None:posts.append(payload);return {'accepted':True}
   return {'id':42}
  with patch('studio.api_connector.request',side_effect=send):
   state=self.c.test(id,state['revision'])
   with self.assertRaises(DeliveryUnknown):self.c.client(state['revision']).create_post(id,'api','Text')
  self.assertEqual(len(posts),1)
 def test_reflected_credential_cannot_become_public_receipt(self):
  import base64
  state=self.c.save(self.data());id=state['accounts'][0]['id']
  for secret in ('author:application-password','application-password',base64.b64encode(b'author:application-password').decode()):
   with self.subTest(secret=secret),patch('studio.api_connector.request',return_value={'id':secret}):
    state=self.c.test(id,self.c.public()['revision'])
    with self.assertRaises(DeliveryUnknown):self.c.client(state['revision']).create_post(id,'api','Text')
 def test_literal_or_retained_secret_cannot_enter_public_config(self):
  for change in ({'payload_template':{'text':'{{text}}','password':'application-password'}},{'target':'https://publisher.example.org/author%3Aapplication-password','test_url':'https://publisher.example.org/me'}):
   with self.subTest(change=change),self.assertRaises(ValueError):self.c.save(self.data(**change))
  first=self.c.save(self.data());id=first['accounts'][0]['id']
  with self.assertRaises(ValueError):self.c.save(self.data(id=id,token='',payload_template={'text':'{{text}}','leaked':'application-password'}))
 def test_rotation_cannot_publish_the_previous_password_in_template(self):
  first=self.c.save(self.data());id=first['accounts'][0]['id']
  with self.assertRaises(ValueError):self.c.save(self.data(id=id,token='author:new-application-password',payload_template={'text':'{{text}}','leak':'application-password'}))
