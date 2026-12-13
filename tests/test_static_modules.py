import http.client
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from studio import server
from studio.store import Store

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)


class StaticModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        store = Store(root / "db")
        app = server.Application(store)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.port = self.httpd.server_port
        # Ephemeral static root used only by tests that need fixture module files.
        self.fixture_static = root / "static"
        (self.fixture_static / "editor").mkdir(parents=True)
        (self.fixture_static / "vendor").mkdir()
        (self.fixture_static / "editor" / "probe.js").write_text("export const probe = 1;\n", encoding="utf-8")
        (self.fixture_static / "editor" / "probe.css").write_text("body{}\n", encoding="utf-8")
        (self.fixture_static / "vendor" / "probe.js").write_text("export const v = 1;\n", encoding="utf-8")
        (root / "secret.py").write_text("SECRET = 1\n", encoding="utf-8")

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, resp, body
        finally:
            conn.close()

    def test_serves_vendor_bundle_as_javascript(self):
        status, resp, body = self.get("/vendor/editor-kit.js")
        self.assertEqual(status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/javascript"))
        self.assertEqual(resp.getheader("Content-Security-Policy"), CSP)
        self.assertGreater(len(body), 0)

    def test_serves_vendor_css(self):
        status, resp, _ = self.get("/vendor/editor-kit.css")
        self.assertEqual(status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/css"))
        self.assertEqual(resp.getheader("Content-Security-Policy"), CSP)

    def test_serves_editor_module(self):
        with mock.patch.object(server, "STATIC", self.fixture_static):
            status, resp, body = self.get("/editor/probe.js")
        self.assertEqual(status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertEqual(resp.getheader("Content-Security-Policy"), CSP)
        self.assertIn(b"probe", body)

    def test_css_only_allowed_under_vendor(self):
        with mock.patch.object(server, "STATIC", self.fixture_static):
            status, _, _ = self.get("/editor/probe.css")
        self.assertEqual(status, 404)

    def test_rejects_traversal(self):
        with mock.patch.object(server, "STATIC", self.fixture_static):
            for path in (
                "/vendor/../server.py",
                "/editor/%2e%2e/x.js",
                "/vendor/x.py",
                "/editor/../../secret.py",
                "/vendor/..%2fsecret.js",
            ):
                with self.subTest(path=path):
                    status, _, _ = self.get(path)
                    self.assertEqual(status, 404)

    def test_unknown_module_404(self):
        for path in ("/vendor/no-such-module.js", "/editor/no-such-module.js", "/vendor/Bad_Name.js"):
            with self.subTest(path=path):
                status, _, _ = self.get(path)
                self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
