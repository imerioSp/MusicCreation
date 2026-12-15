import os
import socket
import unittest

try:
    from support._ai_guard import _is_local_address, install_ai_guard
except ImportError:
    from tests.support._ai_guard import _is_local_address, install_ai_guard

install_ai_guard()

try:
    from google import genai
except ImportError:
    genai = None


class TestNoRealAICalls(unittest.TestCase):
    def test_environment_has_no_live_ai_keys(self):
        self.assertEqual(os.environ.get("TESTING"), "1")
        self.assertEqual(os.environ.get("OPENCODE_LLM_ROUTER"), "0")
        self.assertEqual(os.environ.get("GOOGLE_API_KEY"), "test-key-no-ai-calls")
        self.assertEqual(os.environ.get("OPENROUTER_API_KEY", ""), "")
        self.assertEqual(os.environ.get("OPENCODE_API_KEY", ""), "")
        self.assertEqual(os.environ.get("META_MUSE_ENABLED", "0"), "0")
        self.assertEqual(os.environ.get("META_MUSE_API_KEY", ""), "")

    def test_unmocked_genai_generate_content_is_blocked(self):
        if genai is None:
            self.skipTest("google-genai non installato in questo ambiente")
        client = genai.Client(api_key="test-key-no-ai-calls")
        with self.assertRaises(RuntimeError) as ctx:
            client.models.generate_content(model="gemini-3.8-flash", contents="ping")
        self.assertIn("BLOCCATO", str(ctx.exception))


class TestNoRealNetworkCalls(unittest.TestCase):
    def test_external_connection_is_blocked(self):
        with self.assertRaises(RuntimeError) as ctx:
            socket.create_connection(("203.0.113.1", 80), timeout=0.01)
        self.assertIn("BLOCCATO", str(ctx.exception))

    def test_raw_socket_connect_is_blocked(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                sock.connect(("203.0.113.1", 80))
            self.assertIn("BLOCCATO", str(ctx.exception))
        finally:
            sock.close()

    def test_external_dns_lookup_is_blocked(self):
        with self.assertRaises(RuntimeError) as ctx:
            socket.getaddrinfo("example.com", 80)
        self.assertIn("BLOCCATO", str(ctx.exception))

    def test_loopback_and_unix_addresses_stay_allowed(self):
        self.assertTrue(_is_local_address(("127.0.0.1", 80)))
        self.assertTrue(_is_local_address(("::1", 80, 0, 0)))
        self.assertTrue(_is_local_address("/tmp/socket.sock"))
        self.assertFalse(_is_local_address(("203.0.113.1", 80)))
        self.assertFalse(_is_local_address(("example.com", 443)))


if __name__ == "__main__":
    unittest.main()
