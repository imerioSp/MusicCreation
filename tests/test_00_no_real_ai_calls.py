import os
import unittest

try:
    from support._ai_guard import install_ai_guard
except ImportError:
    from tests.support._ai_guard import install_ai_guard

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


if __name__ == "__main__":
    unittest.main()
