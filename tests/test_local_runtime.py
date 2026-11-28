import io,unittest,subprocess,json
from unittest.mock import patch
from studio import local_runtime
class RuntimeTests(unittest.TestCase):
    def setUp(self):self.assertTrue(hasattr(local_runtime,'ModelLease'),'Managed local lifecycle missing')
    def test_unmanaged_profile_does_not_launch_anything(self):
        with patch('subprocess.Popen') as launch:
            with local_runtime.ModelLease({'local_runtime':''}):pass
            launch.assert_not_called()
    def test_wrong_endpoint_or_model_cannot_invoke_launcher(self):
        for cfg in ({'local_runtime':'flash_next','base_url':'https://example.com/v1','model':'mtplx-flash-next-uncensored-optimized-speed'},
                    {'local_runtime':'flash_next','base_url':'http://127.0.0.1:8002/v1','model':'other'}):
            with self.assertRaises(ValueError):local_runtime.validate_runtime(cfg)
    def test_valid_lease_releases_client_stdin(self):
        class Process:
            stdout=io.StringIO('__EDITORIAL_MODEL_READY__\n')
            stdin=io.StringIO()
            def wait(self,timeout):return 0
            def poll(self):return None
            def terminate(self):pass
            def kill(self):pass
        p=Process()
        cfg={'local_runtime':'flash_next','base_url':'http://127.0.0.1:8002/v1','model':'mtplx-flash-next-uncensored-optimized-speed'}
        with patch('studio.local_runtime.check_dependencies'),patch('studio.local_runtime.verify_served_identity',create=True),patch('pathlib.Path.is_file',return_value=True),patch('studio.local_runtime.subprocess.Popen',return_value=p) as launch:
            with local_runtime.ModelLease(cfg):pass
        self.assertTrue(p.stdin.closed)
        args=launch.call_args.args[0]
        self.assertEqual(args[1],'run')
        self.assertEqual(launch.call_args.kwargs['env']['FLASH_VARIANT'],'uncensored')
    def test_slow_wrapper_is_not_force_terminated(self):
        class Process:
            stdout=io.StringIO('__EDITORIAL_MODEL_READY__\n');stdin=io.StringIO()
            terminated=False;killed=False
            def wait(self,timeout=None):
                if timeout is not None:raise subprocess.TimeoutExpired('wrapper',timeout)
                return 0
            def poll(self):return None
            def terminate(self):self.terminated=True
            def kill(self):self.killed=True
        p=Process();cfg={'local_runtime':'flash_next','base_url':'http://127.0.0.1:8002/v1','model':'mtplx-flash-next-uncensored-optimized-speed'}
        with patch('studio.local_runtime.check_dependencies'),patch('studio.local_runtime.verify_served_identity',create=True),patch('pathlib.Path.is_file',return_value=True),patch('studio.local_runtime.subprocess.Popen',return_value=p):
            with local_runtime.ModelLease(cfg):pass
        self.assertFalse(p.terminated);self.assertFalse(p.killed)
    def test_wrong_advertised_model_is_rejected(self):
        self.assertTrue(hasattr(local_runtime,'verify_served_identity'),'Exact served-model check missing')
        response=io.BytesIO(json.dumps({'data':[{'id':'other-model'}]}).encode())
        with patch('studio.local_runtime.build_opener') as opener:
            opener.return_value.open.return_value=response
            with self.assertRaises(ValueError):local_runtime.verify_served_identity({'base_url':'http://127.0.0.1:8002/v1','model':'expected'})

