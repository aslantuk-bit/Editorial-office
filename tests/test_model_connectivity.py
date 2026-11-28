import unittest,json
from unittest.mock import patch
from studio.model import Model
class Response:
    def __init__(self,status=200,finish='stop'):
        self.status=status;self.finish=finish;self.fp=None
    def read(self,n):return json.dumps({'choices':[{'finish_reason':self.finish,'message':{'content':'{"ok":true}'}}]}).encode()
class Connection:
    response=Response()
    def __init__(self,*args,**kwargs):self.sock=None
    def request(self,*args,**kwargs):pass
    def getresponse(self):return self.response
    def close(self):pass
class ModelConnectivityTests(unittest.TestCase):
    def call(self,response):
        class C(Connection): pass
        C.response=response
        with patch('studio.model.http.client.HTTPConnection',C):
            return Model({'base_url':'http://127.0.0.1:8002/v1','model':'test'}).complete([])
    def test_unauthorized_has_actionable_safe_diagnostic(self):
        with self.assertRaisesRegex(ValueError,'401.*ключ'):self.call(Response(401))
    def test_rate_limit_is_distinct_from_invalid_json(self):
        with self.assertRaisesRegex(ValueError,'429.*лимит'):self.call(Response(429))
    def test_truncation_cannot_be_accepted_as_complete_json(self):
        with self.assertRaisesRegex(ValueError,'обрезан'):self.call(Response(200,'length'))
    def test_existing_wire_format_remains_supported(self):
        self.assertEqual(self.call(Response()),{'ok':True})
    def test_nonstreaming_generation_waits_for_total_request_budget(self):
        with patch('studio.model.http.client.HTTPConnection',return_value=Connection()) as create:
            Model({'base_url':'http://127.0.0.1:8002/v1','model':'test'}).complete([])
        self.assertGreaterEqual(create.call_args.kwargs['timeout'],180)


    def test_managed_flash_editorial_request_disables_unbounded_thinking(self):
        with patch('studio.model.http.client.HTTPConnection',return_value=Connection()) as create:
            conn=create.return_value
            with patch.object(conn,'request') as request:
                Model({'base_url':'http://127.0.0.1:8002/v1','model':'mtplx-flash-next-uncensored-optimized-speed','local_runtime':'flash_next'}).complete([])
            payload=json.loads(request.call_args.kwargs['body'])
        self.assertEqual(payload.get('chat_template_kwargs'),{'enable_thinking':False})
    def test_other_providers_receive_no_vendor_specific_thinking_parameter(self):
        conn=Connection()
        with patch('studio.model.http.client.HTTPConnection',return_value=conn),patch.object(conn,'request') as request:
            Model({'base_url':'http://127.0.0.1:8002/v1','model':'test'}).complete([])
        self.assertNotIn('chat_template_kwargs',json.loads(request.call_args.kwargs['body']))
