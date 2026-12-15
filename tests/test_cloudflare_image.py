import base64
import os
import unittest
import urllib.parse
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import MagicMock, patch

import free_ai_router as far

FAKE_PNG = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 600)
CF_URL = "https://api.cloudflare.com/client/v4/accounts/acct-test/ai/run/@cf/black-forest-labs/flux-1-schnell"


def _cf_reply(raw: bytes = FAKE_PNG) -> dict:
    return {"result": {"image": base64.b64encode(raw).decode("ascii"), "usage": {"neurons": 1}}}


class TestCloudflareFluxImage(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()
        far._RUNTIME_HEALTH.clear()
        far.clear_provider_circuits()

    def _env(self, **extra) -> dict:
        env = {
            "CLOUDFLARE_API_TOKEN": "cf-test-token",
            "CLOUDFLARE_ACCOUNT_ID": "acct-test",
            "CLOUDFLARE_IMAGE_ENABLED": "1",
            "CLOUDFLARE_IMAGE_MODEL": "",
            "META_MUSE_ENABLED": "0",
            "META_MUSE_IMAGE_ENABLED": "0",
            "OPENROUTER_API_KEY": "",
            "OPENCODE_API_KEY": "",
            "FREE_AI_ROUTER_ENABLED": "1",
        }
        env.update(extra)
        return env

    def _gemini_must_not_run(self):
        raise AssertionError("Gemini non doveva essere chiamato")

    def test_flux_is_first_image_model(self):
        with patch.dict(os.environ, self._env(), clear=False):
            with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                with patch("free_ai_router._http_post_json", return_value=_cf_reply()) as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        self._gemini_must_not_run,
                        model="gemini-3.1-flash-lite-image",
                        contents="Copertina phonk",
                        task_kind="image_gen",
                    )
        self.assertEqual(used, "cloudflare/@cf/black-forest-labs/flux-1-schnell")
        self.assertEqual(resp.provider, "cloudflare_ai")
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.data, FAKE_PNG)
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.mime_type, "image/png")
        self.assertEqual(mock_post.call_args.args[0], CF_URL)
        self.assertEqual(mock_post.call_args.kwargs["payload"]["prompt"], "Copertina phonk")

    def test_model_override_from_env(self):
        with patch.dict(os.environ, self._env(CLOUDFLARE_IMAGE_MODEL="custom/flux-x"), clear=False):
            with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                with patch("free_ai_router._http_post_json", return_value=_cf_reply()) as mock_post:
                    _, used = far.generate_with_free_cascade(
                        self._gemini_must_not_run,
                        model="gemini-3.1-flash-lite-image",
                        contents="Cover",
                        task_kind="image_gen",
                    )
        self.assertEqual(used, "cloudflare/custom/flux-x")
        self.assertIn("/run/custom/flux-x", mock_post.call_args.args[0])

    def test_flux_failure_falls_back_to_gemini_and_logs_reason(self):
        gemini = MagicMock(text="gemini-img")
        buf = StringIO()
        with patch.dict(os.environ, self._env(), clear=False):
            with patch("free_ai_router._http_post_json", side_effect=RuntimeError("HTTP 500 upstream")):
                with redirect_stdout(buf):
                    resp, used = far.generate_with_free_cascade(
                        lambda: (gemini, "gemini-3.1-flash-lite-image"),
                        model="gemini-3.1-flash-lite-image",
                        contents="Cover",
                        task_kind="image_gen",
                    )
        self.assertEqual(used, "gemini-3.1-flash-lite-image")
        self.assertIs(resp, gemini)
        self.assertIn("Cloudflare AI", buf.getvalue())
        self.assertIn("HTTP 500 upstream", buf.getvalue())
        self.assertNotIn("Traceback", buf.getvalue())

    def test_flux_failure_then_meta_muse_image(self):
        meta_img_reply = {"data": [{"b64_json": base64.b64encode(FAKE_PNG).decode("ascii")}]}
        seen_urls = []

        def fake_post(url, **kwargs):
            seen_urls.append(url)
            if urllib.parse.urlparse(url).hostname == "api.cloudflare.com":
                raise RuntimeError("HTTP 503")
            return meta_img_reply

        env = self._env(
            META_MUSE_ENABLED="1",
            META_MUSE_IMAGE_ENABLED="1",
            META_MUSE_API_KEY="meta-key-123",
        )
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                with patch("free_ai_router._http_post_json", side_effect=fake_post):
                    _, used = far.generate_with_free_cascade(
                        self._gemini_must_not_run,
                        model="gemini-3.1-flash-lite-image",
                        contents="Cover",
                        task_kind="image_gen",
                    )
        self.assertEqual(used, "meta/muse-image-1.0")
        self.assertEqual(urllib.parse.urlparse(seen_urls[0]).hostname, "api.cloudflare.com")
        self.assertEqual(urllib.parse.urlparse(seen_urls[1]).hostname, "api.meta.ai")

    def test_no_credentials_skips_cloudflare(self):
        with patch.dict(os.environ, self._env(CLOUDFLARE_API_TOKEN="", CLOUDFLARE_ACCOUNT_ID=""), clear=False):
            with patch("free_ai_router._http_post_json") as mock_post:
                _, used = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="gemini-img"), "gemini-3.1-flash-lite-image"),
                    model="gemini-3.1-flash-lite-image",
                    contents="Cover",
                    task_kind="image_gen",
                )
        mock_post.assert_not_called()
        self.assertEqual(used, "gemini-3.1-flash-lite-image")

    def test_generate_image_helper_is_reusable(self):
        with patch.dict(os.environ, self._env(), clear=False):
            with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                with patch("free_ai_router._http_post_json", return_value=_cf_reply()):
                    resp = far.generate_image("Poster minimal")
        self.assertEqual(resp.provider, "cloudflare_ai")
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.data, FAKE_PNG)

    def test_extractor_accepts_openai_style_b64(self):
        data = {"data": [{"b64_json": base64.b64encode(FAKE_PNG).decode("ascii")}]}
        raw, mime = far._extract_cloudflare_image_payload(data)
        self.assertEqual(raw, FAKE_PNG)
        self.assertEqual(mime, "image/png")


if __name__ == "__main__":
    unittest.main()
