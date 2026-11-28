import base64,unittest
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import urlsplit
from studio import api_connector as api
from studio.delivery import DeliveryRejected,DeliveryUnknown
from tests.test_native_transport import Connection,Response
class APITransportTests(unittest.TestCase):
 def wire(self,c):return patch('studio.api_connector.PinnedHTTPS',return_value=c)
 def dns(self):return patch('studio.api_connector.validate_public_url',return_value=(urlsplit('https://publisher.example.org/posts'),'8.8.8.8'))
 def test_public_ip_is_pinned_and_basic_stays_in_header(self):
  c=Connection();c.response=Response(200,b'{"id":42}')
  with self.dns(),self.wire(c) as factory:r=api.request('https://publisher.example.org/posts','author:private-password','Basic',{'text':'Құқық'})
  self.assertEqual(r['id'],42);factory.assert_called_once_with('publisher.example.org','8.8.8.8',443)
  args,kw=c.requests[0];self.assertEqual(args,('POST','/posts'));self.assertNotIn(b'private-password',kw['body']);self.assertEqual(kw['headers']['Authorization'],'Basic '+base64.b64encode(b'author:private-password').decode())
 def test_redirect_is_not_followed_or_given_credentials(self):
  c=Connection();c.response=Response(302,b'')
  with self.dns(),self.wire(c):
   with self.assertRaises(DeliveryUnknown):api.request('https://publisher.example.org/posts','secret','Bearer',{'text':'Text'})
  self.assertEqual(len(c.requests),1)
 def test_consent_is_rechecked_after_dns_tls_before_post(self):
  c=Connection();changed=[];c.connect=lambda:changed.append(True)
  @contextmanager
  def guard():
   if changed:raise DeliveryRejected('changed')
   yield
  with self.dns(),self.wire(c):
   with self.assertRaises(DeliveryRejected):api.request('https://publisher.example.org/posts','secret','Bearer',{'text':'Text'},write_guard=guard)
  self.assertFalse(c.requests)
