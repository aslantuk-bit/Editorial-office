import unittest
from unittest.mock import patch
from studio import tls
class TLSTests(unittest.TestCase):
    def test_missing_python_ca_uses_system_bundle(self):
        self.assertTrue(hasattr(tls,"tls_context"),"System certificate fallback missing")
        with patch("ssl.get_default_verify_paths") as paths,patch("ssl.create_default_context") as context,patch("pathlib.Path.is_file",return_value=True):
            paths.return_value.cafile=None
            tls.tls_context()
            self.assertEqual(context.call_args.kwargs.get("cafile"),"/etc/ssl/cert.pem")

