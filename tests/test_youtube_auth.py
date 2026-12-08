import io
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import youtube_auth


class TestYoutubeAuth(unittest.TestCase):
    def test_get_env_or_prompt_reads_env(self):
        with patch.dict(os.environ, {"YT_CLIENT_ID": "cid"}, clear=False):
            self.assertEqual(youtube_auth._get_env_or_prompt("YT_CLIENT_ID"), "cid")

    def test_get_env_or_prompt_prompts_when_missing(self):
        with patch.dict(os.environ, {"YT_CLIENT_ID": ""}, clear=False):
            with patch("builtins.input", return_value="typed-id") as inp:
                self.assertEqual(youtube_auth._get_env_or_prompt("YT_CLIENT_ID", secret=False), "typed-id")
                inp.assert_called_once()

    def test_get_env_or_prompt_uses_getpass_for_secret(self):
        with patch.dict(os.environ, {"YT_CLIENT_SECRET": ""}, clear=False):
            with patch("getpass.getpass", return_value="secret") as gp:
                self.assertEqual(youtube_auth._get_env_or_prompt("YT_CLIENT_SECRET", secret=True), "secret")
                gp.assert_called_once()

    def test_build_client_config_desktop(self):
        cfg = youtube_auth.build_client_config("id123", "sec456")
        self.assertIn("installed", cfg)
        installed = cfg["installed"]
        self.assertEqual(installed["client_id"], "id123")
        self.assertEqual(installed["client_secret"], "sec456")
        self.assertEqual(installed["auth_uri"], "https://accounts.google.com/o/oauth2/auth")
        self.assertEqual(installed["token_uri"], "https://oauth2.googleapis.com/token")
        self.assertEqual(installed["redirect_uris"], ["http://localhost"])

    def _fake_flow(self, refresh_token="rtok_abc"):
        fake_creds = MagicMock()
        fake_creds.refresh_token = refresh_token
        fake_flow = MagicMock()
        fake_flow.run_local_server.return_value = fake_creds

        fake_flow_cls = MagicMock()
        fake_flow_cls.from_client_config.return_value = fake_flow

        fake_module = MagicMock()
        fake_module.InstalledAppFlow = fake_flow_cls

        fake_pkg = MagicMock()
        return fake_pkg, fake_module, fake_flow_cls, fake_flow

    def test_run_oauth_flow_returns_refresh_token(self):
        fake_pkg, fake_module, fake_flow_cls, fake_flow = self._fake_flow()
        with patch.dict("sys.modules", {"google_auth_oauthlib": fake_pkg, "google_auth_oauthlib.flow": fake_module}):
            token = youtube_auth.run_oauth_flow("id123", "sec456")

        self.assertEqual(token, "rtok_abc")
        fake_flow_cls.from_client_config.assert_called_once()
        args, kwargs = fake_flow_cls.from_client_config.call_args
        self.assertEqual(args[0]["installed"]["client_id"], "id123")
        self.assertEqual(args[0]["installed"]["client_secret"], "sec456")
        passed_scopes = kwargs.get("scopes", args[1] if len(args) > 1 else None)
        self.assertEqual(passed_scopes, youtube_auth.SCOPES)
        fake_flow.run_local_server.assert_called_once_with(port=0, open_browser=False, prompt="consent")

    def test_run_oauth_flow_verifies_channel_when_requested(self):
        fake_pkg, fake_module, _fake_flow_cls, fake_flow = self._fake_flow()
        creds = fake_flow.run_local_server.return_value
        with patch.dict("sys.modules", {"google_auth_oauthlib": fake_pkg, "google_auth_oauthlib.flow": fake_module}):
            with patch.object(youtube_auth, "_print_channel_identity") as show:
                token = youtube_auth.run_oauth_flow("id", "sec", verify_channel=True)
        self.assertEqual(token, "rtok_abc")
        show.assert_called_once_with(creds)

    def test_write_token_file_content_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "token.txt")
            written = youtube_auth.write_token_file(path, "tok_file")
            self.assertEqual(written, os.path.abspath(path))
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "tok_file\n")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def _run_main(self, argv, out_path, token="tok123"):
        buf = io.StringIO()
        env = {"YT_CLIENT_ID": "id", "YT_CLIENT_SECRET": "sec"}
        with patch.dict(os.environ, env, clear=False):
            with patch.object(youtube_auth, "run_oauth_flow", return_value=token) as run:
                with redirect_stdout(buf):
                    rc = youtube_auth.main(list(argv) + ["--out", out_path])
        return rc, run, buf.getvalue()

    def test_main_default_channel_itphonk_writes_file_not_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "yt_itphonk.txt")
            rc, run, out = self._run_main([], out_path)
            with open(out_path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "tok123\n")
        self.assertEqual(rc, 0)
        run.assert_called_once_with("id", "sec", verify_channel=True)
        self.assertIn("=== NUOVO REFRESH TOKEN ITPHONK scritto in", out)
        self.assertNotIn("tok123", out)
        self.assertNotIn("sec", out.replace("YT_CLIENT_SECRET", ""))

    def test_main_channel_spim(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "yt_spim.txt")
            rc, run, out = self._run_main(["--channel", "spim"], out_path, token="tok456")
            with open(out_path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "tok456\n")
        self.assertEqual(rc, 0)
        run.assert_called_once_with("id", "sec", verify_channel=True)
        self.assertIn("=== NUOVO REFRESH TOKEN SPIM scritto in", out)
        self.assertNotIn("tok456", out)

    def test_main_missing_creds_exits(self):
        with patch.dict(os.environ, {"YT_CLIENT_ID": "", "YT_CLIENT_SECRET": ""}, clear=False):
            with patch("builtins.input", return_value=""):
                with patch("getpass.getpass", return_value=""):
                    with self.assertRaises(SystemExit):
                        youtube_auth.main([])

    def test_scope_is_youtube_upload(self):
        self.assertEqual(youtube_auth.YT_UPLOAD_SCOPE, "https://www.googleapis.com/auth/youtube.upload")
        self.assertEqual(
            youtube_auth.SCOPES,
            [
                "https://www.googleapis.com/auth/youtube",
                "https://www.googleapis.com/auth/youtube.force-ssl",
                "https://www.googleapis.com/auth/yt-analytics.readonly",
            ],
        )


class TestYoutubeAuthEdgeCases(unittest.TestCase):
    @staticmethod
    def _patched_flow(creds):
        fake_flow = MagicMock()
        fake_flow.run_local_server.return_value = creds

        fake_flow_cls = MagicMock()
        fake_flow_cls.from_client_config.return_value = fake_flow

        fake_module = MagicMock()
        fake_module.InstalledAppFlow = fake_flow_cls

        fake_pkg = MagicMock()
        modules = {"google_auth_oauthlib": fake_pkg, "google_auth_oauthlib.flow": fake_module}
        return patch.dict("sys.modules", modules), fake_flow_cls, fake_flow

    def test_empty_refresh_token_raises(self):
        creds = MagicMock()
        creds.refresh_token = "   "
        patcher, _, _ = self._patched_flow(creds)
        with patcher:
            with self.assertRaisesRegex(RuntimeError, "refresh token"):
                youtube_auth.run_oauth_flow("id", "sec")

    def test_none_refresh_token_raises(self):
        creds = MagicMock()
        creds.refresh_token = None
        patcher, _, _ = self._patched_flow(creds)
        with patcher:
            with self.assertRaises(RuntimeError):
                youtube_auth.run_oauth_flow("id", "sec")

    def test_custom_scopes_are_forwarded(self):
        creds = MagicMock()
        creds.refresh_token = "rtok_custom"
        patcher, fake_flow_cls, _ = self._patched_flow(creds)
        custom = ["https://www.googleapis.com/auth/youtube.readonly"]
        with patcher:
            token = youtube_auth.run_oauth_flow("id", "sec", scopes=custom)
        self.assertEqual(token, "rtok_custom")
        _, kwargs = fake_flow_cls.from_client_config.call_args
        self.assertEqual(kwargs["scopes"], custom)

    def test_refresh_token_is_stripped(self):
        creds = MagicMock()
        creds.refresh_token = "  rtok_padded \n"
        patcher, _, _ = self._patched_flow(creds)
        with patcher:
            token = youtube_auth.run_oauth_flow("id", "sec")
        self.assertEqual(token, "rtok_padded")

    def test_env_value_is_trimmed(self):
        with patch.dict(os.environ, {"YT_CLIENT_ID": "  cid  "}, clear=False):
            self.assertEqual(youtube_auth._get_env_or_prompt("YT_CLIENT_ID"), "cid")

    def test_main_missing_creds_message(self):
        with patch.dict(os.environ, {"YT_CLIENT_ID": "  ", "YT_CLIENT_SECRET": "  "}, clear=False):
            with patch("builtins.input", return_value="  "):
                with patch("getpass.getpass", return_value="  "):
                    with self.assertRaises(SystemExit) as ctx:
                        youtube_auth.main([])
        self.assertIn("obbligatori", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
