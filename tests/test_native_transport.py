import unittest
from unittest.mock import patch
from studio.native import request
from studio.delivery import DeliveryRejected,DeliveryUnknown
class Response:
 def __init__(self,status,body):self.status=status;self.body=body;self.length=len(body)
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self,n):return self.body[:n]
class Connection:
 def __init__(self,*args,**kwargs):self.sock=None;self.requests=[];self.response=Response(200,b'{"ok":true}')
 def connect(self):pass
 def request(self,*args,**kwargs):self.requests.append((args,kwargs))
 def getresponse(self):return self.response
 def close(self):pass
class TransportTests(unittest.TestCase):
 def test_redirect_is_not_followed_and_secret_not_in_errors(self):
  c=Connection();c.response=Response(302,b'https://evil.example/secret-token')
  with patch('studio.native.http.client.HTTPSConnection',return_value=c):
   with self.assertRaises(DeliveryUnknown) as e:request('api.telegram.org','/botsecret-token/sendMessage','secret-token',{'text':'Secret text'},True)
  self.assertEqual(len(c.requests),1);self.assertNotIn('secret-token',str(e.exception));self.assertNotIn('Secret text',str(e.exception))
 def test_connection_failure_is_rejected_before_any_post(self):
  c=Connection()
  with patch('studio.native.http.client.HTTPSConnection',return_value=c),patch('studio.native._connect',side_effect=OSError('secret-token')):
   with self.assertRaises(DeliveryRejected) as e:request('graph.facebook.com','/v25.0/42/feed','secret-token',{'message':'Text'},True)
  self.assertFalse(c.requests);self.assertNotIn('secret-token',str(e.exception))
 def test_lost_response_after_write_is_unknown_and_has_no_retry(self):
  c=Connection()
  with patch('studio.native.http.client.HTTPSConnection',return_value=c),patch.object(c,'getresponse',side_effect=OSError('echo-secret')):
   with self.assertRaises(DeliveryUnknown):request('api.linkedin.com','/v2/ugcPosts','secret',{'text':'Text'},True)
  self.assertEqual(len(c.requests),1)
 def test_fixed_host_and_bearer_only_on_official_nontelegram_host(self):
  with self.assertRaises(DeliveryRejected):request('evil.example','/foo','secret',{})
  c=Connection()
  with patch('studio.native.http.client.HTTPSConnection',return_value=c):request('graph.facebook.com','/v25.0/me','secret')
  self.assertEqual(c.requests[0][1]['headers']['Authorization'],'Bearer secret')
 def test_linkedin_accepts_header_only_success(self):
  c=Connection();c.response=Response(201,b'');c.response.getheader=lambda name,default=None:'urn:li:share:123' if name.lower()=='x-restli-id' else default
  with patch('studio.native.http.client.HTTPSConnection',return_value=c):result=request('api.linkedin.com','/rest/posts','secret',{'commentary':'Text'},True)
  self.assertEqual(result['id'],'urn:li:share:123')
  self.assertTrue(c.requests[0][1]['headers']['LinkedIn-Version'])
 def test_write_guard_runs_after_connection_and_before_bytes(self):
  from contextlib import contextmanager
  conn=Connection();revoked=[]
  def connect():revoked.append(True)
  conn.connect=connect
  @contextmanager
  def guard():
   if revoked:raise DeliveryRejected('consent revoked')
   yield
  with patch('studio.native.http.client.HTTPSConnection',return_value=conn):
   with self.assertRaises(DeliveryRejected):request('api.linkedin.com','/rest/posts','secret',{'text':'Text'},True,write_guard=guard)
  self.assertFalse(conn.requests)
