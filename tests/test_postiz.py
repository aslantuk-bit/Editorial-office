import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from studio.store import Store
from tests.test_providers import MemorySecrets


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        from studio.postiz import PostizConnection
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "studio.db")
        self.secrets = MemorySecrets()
        self.connection = PostizConnection(self.store, self.secrets)
        self.data = {"base_url": "https://postiz.example/api/public/v1", "api_key": "private-test-key"}

    def test_rotation_invalidates_revision_and_keeps_secret_out_of_sqlite_and_public(self):
        self.assertFalse(self.connection.public()["configured"])
        saved = self.connection.save(self.data)
        self.assertEqual(set(saved), {"base_url", "key_present", "revision", "configured"})
        self.assertTrue(saved["configured"])
        self.assertEqual(self.connection.save({"api_key": ""}), saved)
        with self.assertRaises(ValueError):
            self.connection.save({"base_url": "https://other.example/api/public/v1"})
        rotated = self.connection.save({"api_key": "second-test-key"})
        self.assertNotEqual(rotated["revision"], saved["revision"])
        with self.assertRaises(ValueError):
            self.connection.client(saved["revision"])
        self.assertNotIn("private-test-key", self.secrets.values.values())
        self.assertNotIn("second-test-key", repr(self.connection.client(rotated["revision"])))
        with self.store.connect() as db:
            for line in db.iterdump():
                self.assertNotIn("private-test-key", line)
                self.assertNotIn("second-test-key", line)
        self.connection.remove_key()
        self.assertFalse(self.connection.public()["key_present"])
        with self.assertRaises(ValueError):
            self.connection.client(rotated["revision"])

    def test_secret_reference_copied_to_another_workspace_is_unusable(self):
        from studio.postiz import PostizConnection
        saved = self.connection.save(self.data)
        other = Store(Path(self.store.path).with_name("restored.db"))
        with self.store.connect() as db:
            for key, value in db.execute("SELECT key, data FROM settings"):
                other.set_setting(key, json.loads(value))
        copied = PostizConnection(other, self.secrets)
        self.assertFalse(copied.public()["configured"])
        with self.assertRaises(ValueError):
            copied.client(saved["revision"])
        copied.remove_key()
        self.assertTrue(self.connection.client(saved["revision"]))

    def test_failed_database_write_preserves_previous_credential(self):
        saved = self.connection.save(self.data)
        with patch.object(self.store, "set_setting", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.connection.save({"api_key": "lost-write"})
        self.assertEqual(self.connection.public(), saved)
        self.assertEqual(list(self.secrets.values.values()), ["private-test-key"])

    def test_failed_revocation_keeps_active_metadata_and_secret_consistent(self):
        saved = self.connection.save(self.data)
        with patch.object(self.store, "set_setting", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.connection.remove_key()
        self.assertEqual(self.connection.public(), saved)
        self.connection.client(saved["revision"])

    def test_committed_rotation_reports_warning_and_recovers_cleanup_after_restart(self):
        from studio.postiz import PostizConnection
        saved = self.connection.save(self.data)
        with patch.object(self.secrets, "delete", side_effect=ValueError("Keychain locked")):
            rotated = self.connection.save({"base_url": "https://new.example/public/v1", "api_key": "new-key"})
        self.assertTrue(rotated["configured"])
        self.assertTrue(rotated.get("warning"))
        with self.assertRaises(ValueError):
            self.connection.client(saved["revision"])
        self.connection.client(rotated["revision"])
        restarted = PostizConnection(self.store, self.secrets)
        self.assertTrue(restarted.public().get("warning"))
        cleaned = restarted.save({"api_key": ""})
        self.assertFalse(cleaned.get("warning"))
        self.assertEqual(cleaned["revision"], rotated["revision"])
        self.assertEqual(list(self.secrets.values.values()), ["new-key"])

    def test_committed_revocation_survives_database_failure_acknowledging_deletion(self):
        self.connection.save(self.data)
        persist = self.store.set_setting

        def fail_after_deletion(key, data):
            if not self.secrets.values:
                raise OSError("disk full")
            return persist(key, data)

        with patch.object(self.store, "set_setting", side_effect=fail_after_deletion):
            revoked = self.connection.remove_key()
        self.assertFalse(revoked["configured"])
        self.assertTrue(revoked.get("warning"))
        self.assertFalse(self.secrets.values)
        self.assertEqual(revoked, self.connection.public())
        retried = self.connection.remove_key()
        self.assertFalse(retried.get("warning"))
        self.assertEqual(retried["revision"], revoked["revision"])

    def test_revocation_with_locked_keychain_blocks_dispatch_until_cleanup(self):
        from studio.postiz import PostizConnection
        saved = self.connection.save(self.data)
        with patch.object(self.secrets, "delete", side_effect=ValueError("Keychain locked")):
            revoked = self.connection.remove_key()
        self.assertFalse(revoked["configured"])
        self.assertTrue(revoked.get("warning"))
        with self.assertRaises(ValueError):
            self.connection.client(saved["revision"])
        restarted = PostizConnection(self.store, self.secrets)
        restarted.remove_key()
        self.assertFalse(restarted.public().get("warning"))
        self.assertFalse(self.secrets.values)

    def test_failed_activation_and_cleanup_leave_new_secret_recoverable(self):
        from studio.postiz import PostizConnection
        saved = self.connection.save(self.data)
        persist = self.store.set_setting

        def fail_while_new_secret_exists(key, data):
            if "uncommitted-key" in self.secrets.values.values():
                raise OSError("disk full")
            return persist(key, data)

        with patch.object(self.store, "set_setting", side_effect=fail_while_new_secret_exists), \
                patch.object(self.secrets, "delete", side_effect=ValueError("Keychain locked")):
            with self.assertRaises(OSError):
                self.connection.save({"api_key": "uncommitted-key"})
        restarted = PostizConnection(self.store, self.secrets)
        self.assertTrue(restarted.public().get("warning"))
        self.assertEqual(restarted.public()["revision"], saved["revision"])
        restarted.save({})
        self.assertEqual(list(self.secrets.values.values()), ["private-test-key"])

    def test_unavailable_or_missing_key_fails_closed(self):
        saved = self.connection.save(self.data)
        with patch.object(self.secrets, "set", side_effect=ValueError("Keychain unavailable")):
            with self.assertRaises(ValueError):
                self.connection.save({"api_key": "new-key"})
        self.assertEqual(self.connection.public(), saved)
        self.secrets.values.clear()
        with self.assertRaises(ValueError):
            self.connection.client(saved["revision"])

    def test_urls_and_key_headers_are_validated_before_persisting(self):
        for url in ("http://postiz.example/api/public/v1", "https://user@host.example/v1",
                    "https://host.example/v1#frag", "https://host.example/v1?q=1",
                    "https://host.example:88888/v1", "https://host.example/\nother",
                    "http://127.0.0.1.example/v1", "ftp://127.0.0.1/v1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.connection.save({**self.data, "base_url": url})
        with self.assertRaises(ValueError):
            self.connection.save({**self.data, "api_key": "header\nforgery"})
        self.assertFalse(self.connection.public()["configured"])


class IPv6Tests(unittest.TestCase):
    def test_ipv6_connection_preserves_literal_host_and_applies_scheme_default_port(self):
        from studio.postiz import DeliveryRejected, PostizClient
        for url, host, port in (("http://[::1]/api", "::1", 80),
                                ("https://[2001:db8::42]/api", "2001:db8::42", 443),
                                ("https://[2001:db8::42]:8443/api", "2001:db8::42", 8443)):
            with self.subTest(url=url):
                destinations = []
                def inspect(connection, deadline):
                    destinations.append((connection.host, connection.port))
                    raise OSError("Offline test")
                with patch("studio.postiz._connect_before", inspect), self.assertRaises(DeliveryRejected):
                    PostizClient(url, "fixture-key").integrations()
                self.assertEqual(destinations, [(host, port)])


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_fixture(None)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.handle_fixture(body)

    def handle_fixture(self, body):
        self.server.requests.append((self.path, self.headers.get("Authorization"), body))
        status, response = self.server.responses.pop(0)
        if status is None:  # Drop socket after taking the request.
            return
        self.send_response(status)
        if status in (302, 307):
            self.send_header("Location", "/must-never-follow")
        data = response if isinstance(response, bytes) else json.dumps(response).encode()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def log_message(self, *args):
        pass


class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        from studio.postiz import PostizClient
        self.server.requests = []
        self.server.responses = []
        self.client = PostizClient(f"http://127.0.0.1:{self.server.server_port}/api/public/v1/",
                                   "fixture-api-key")
        self.channel = {"id": "account-1", "identifier": "linkedin-page", "name": "Редакция",
                        "disabled": False}
        self.receipt = [{"postId": "post-123", "integration": "account-1"}]

    def test_listing_sends_raw_auth_and_discards_private_fields(self):
        self.server.responses = [(200, [{**self.channel, "profile": "private-info"}])]
        with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "no_proxy": ""}, clear=True):
            self.assertEqual(self.client.integrations(), [self.channel])
        self.assertEqual(self.server.requests, [("/api/public/v1/integrations", "fixture-api-key", None)])

    def test_unicode_display_names_with_emoji_and_spaces_round_trip(self):
        channel = {**self.channel, "name": "Команда 👩‍💻"}
        self.server.responses = [(200, [channel])]
        self.assertEqual(self.client.integrations(), [channel])

    def test_post_rechecks_target_and_sends_exact_approved_text_for_one_account(self):
        for platform, provider in (("linkedin", "linkedin-page"), ("linkedin", "linkedin"),
                                   ("facebook", "facebook"), ("telegram", "telegram")):
            with self.subTest(platform=platform, provider=provider):
                channel = {**self.channel, "identifier": provider}
                self.server.requests = []
                self.server.responses = [(200, [channel]), (201, self.receipt)]
                content = "  Қазақстан\n\nA & B\n"
                receipt = self.client.create_post("account-1", platform, content)
                self.assertEqual(receipt, {"post_id": "post-123", "integration_id": "account-1"})
                self.assertEqual(len(self.server.requests), 2)
                path, authorization, body = self.server.requests[1]
                self.assertEqual((path, authorization), ("/api/public/v1/posts", "fixture-api-key"))
                self.assertEqual(body["type"], "now")
                self.assertFalse(body["shortLink"])
                self.assertEqual(body["posts"], [{
                    "integration": {"id": "account-1"}, "value": [{"content": content, "image": []}],
                    "settings": {"__type": provider},
                }])

    def test_missing_disabled_mismatched_or_ambiguous_account_prevents_write(self):
        from studio.postiz import DeliveryRejected
        for channels in ([], [{**self.channel, "disabled": True}], [{**self.channel, "disabled": "false"}],
                         [{**self.channel, "identifier": "telegram"}], [self.channel, self.channel]):
            with self.subTest(channels=channels):
                self.server.requests = []
                self.server.responses = [(200, channels)]
                with self.assertRaises(DeliveryRejected):
                    self.client.create_post("account-1", "linkedin", "text")
                self.assertEqual([r[2] for r in self.server.requests], [None])

    def test_request_deadline_includes_connect_and_never_sends_late_credentials(self):
        from studio.postiz import DeliveryRejected
        release = threading.Event()
        resolving = threading.Event()
        finished = threading.Event()
        lookup = socket.getaddrinfo

        def delayed_lookup(*args, **kwargs):
            resolving.set()
            release.wait(3)
            return lookup(*args, **kwargs)

        result = []
        def request():
            try:
                self.client.integrations()
            except ValueError as error:
                result.append(error)
            finally:
                finished.set()

        with patch("studio.postiz._TIMEOUT", 0.15), patch("socket.getaddrinfo", delayed_lookup):
            worker = threading.Thread(target=request)
            worker.start()
            try:
                self.assertTrue(resolving.wait(1))
                self.assertTrue(finished.wait(1), "A slow resolver blocked the caller beyond the request deadline")
            finally:
                release.set()
                worker.join(2)
        self.assertIsInstance(result[0], DeliveryRejected)
        self.assertEqual(self.server.requests, [])

    def test_get_redirect_is_never_followed(self):
        self.server.responses = [(307, {"info": "private-provider-message"})]
        with self.assertRaises(ValueError) as ctx:
            self.client.integrations()
        self.assertNotIn("private-provider-message", str(ctx.exception))
        self.assertEqual(len(self.server.requests), 1)

    def test_uncertain_replies_never_succeed_retry_or_expose_response(self):
        from studio.postiz import DeliveryUnknown
        for reply in ((302, b""), (409, b""), (500, b"private-provider-message"), (None, None),
                      (201, b"private-provider-message"), (201, b"[" * (1024 * 1024 + 1)),
                      (201, []), (201, [{"postId": "post", "integration": "wrong"}]),
                      (201, b'[{"postId":"a","postId":"b","integration":"account-1"}]'),
                      (201, self.receipt * 2)):
            with self.subTest(status=reply[0]):
                self.server.requests = []
                self.server.responses = [(200, [self.channel]), reply]
                with self.assertRaises(DeliveryUnknown) as ctx:
                    self.client.create_post("account-1", "linkedin", "test")
                self.assertNotIn("private-provider-message", str(ctx.exception))
                self.assertNotIn("fixture-api-key", str(ctx.exception))
                self.assertEqual(len(self.server.requests), 2)

    def test_definitive_status_is_rejected_and_provider_error_is_private(self):
        from studio.postiz import DeliveryRejected
        self.server.responses = [(200, [self.channel]), (422, b"fixture-api-key private-provider-message")]
        with self.assertRaises(DeliveryRejected) as ctx:
            self.client.create_post("account-1", "linkedin", "test")
        self.assertIn("422", str(ctx.exception))
        self.assertNotIn("fixture-api-key", str(ctx.exception))
        self.assertNotIn("private-provider-message", str(ctx.exception))
