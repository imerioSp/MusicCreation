import importlib
import sys
import unittest
from pathlib import Path

from tests.support._test_env import install_test_env

install_test_env()

REPO_ROOT = Path(__file__).resolve().parents[1]
VERCEL_BOT_DIR = REPO_ROOT / "vercel_bot"


class TestVercelBundleImport(unittest.TestCase):
    def test_youtube_auth_importable_with_vercel_bot_root(self):
        """Regressione #111/#112: youtube_auth deve essere nel bundle vercel_bot."""
        saved = list(sys.path)
        removed = {}
        try:
            # Simula runtime Vercel: solo vercel_bot come root (niente root repo).
            sys.path = [p for p in sys.path if Path(p or ".").resolve() != REPO_ROOT]
            if str(VERCEL_BOT_DIR) not in [str(Path(p).resolve()) for p in sys.path if p]:
                sys.path.insert(0, str(VERCEL_BOT_DIR))
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth") or mod_name == "youtube_auth":
                    removed[mod_name] = sys.modules.pop(mod_name)
            mod = importlib.import_module("api.youtube_auth")
            self.assertTrue(callable(getattr(mod, "build_google_oauth_flow", None)))
            self.assertTrue(callable(getattr(mod, "is_allowed_channel", None)))
        finally:
            sys.path[:] = saved
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth"):
                    sys.modules.pop(mod_name, None)
            sys.modules.update(removed)

    def test_webhook_youtube_auth_importable_with_vercel_bot_root(self):
        """Regressione: import api.webhook_youtube_auth non deve fallire senza root repo."""
        saved = list(sys.path)
        removed = {}
        try:
            sys.path = [p for p in sys.path if Path(p or ".").resolve() != REPO_ROOT]
            if str(VERCEL_BOT_DIR) not in [str(Path(p).resolve()) for p in sys.path if p]:
                sys.path.insert(0, str(VERCEL_BOT_DIR))
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth"):
                    removed[mod_name] = sys.modules.pop(mod_name)
            mod = importlib.import_module("api.webhook_youtube_auth")
            self.assertTrue(callable(getattr(mod, "handle_refreshtoken_command", None)))
        finally:
            sys.path[:] = saved
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth"):
                    sys.modules.pop(mod_name, None)
            sys.modules.update(removed)

    def test_api_webhook_importable_with_vercel_bot_root(self):
        """Regressione: import api.webhook non deve sollevare ModuleNotFoundError (simula root=vercel_bot)."""
        saved = list(sys.path)
        removed = {}
        try:
            sys.path = [p for p in sys.path if Path(p or ".").resolve() != REPO_ROOT]
            if str(VERCEL_BOT_DIR) not in [str(Path(p).resolve()) for p in sys.path if p]:
                sys.path.insert(0, str(VERCEL_BOT_DIR))
            # Rimuovi solo i moduli coinvolti nella catena rotta, per forzare re-import reale.
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth"):
                    removed[mod_name] = sys.modules.pop(mod_name)
            try:
                importlib.import_module("api.webhook")
            except ModuleNotFoundError as e:
                self.fail(f"import api.webhook fallito con root=vercel_bot: {e}")
        finally:
            sys.path[:] = saved
            for mod_name in list(sys.modules):
                if mod_name in ("api.youtube_auth", "api.webhook_youtube_auth"):
                    sys.modules.pop(mod_name, None)
            sys.modules.update(removed)
