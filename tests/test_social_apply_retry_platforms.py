"""Il retry social rispetta le piattaforme selezionate dalla GUI."""
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env({})

import social_apply  # noqa: E402


class TestSocialApplyRetryPlatforms(unittest.TestCase):
    def _run(self, platforms, target_platform, apply_mock):
        proposal = {"id": "p1", "status": "error", "platform": target_platform}
        with patch.object(social_apply, "PROPOSAL_ID", "p1"), \
             patch.object(social_apply, "RETRY_PLATFORMS", platforms), \
             patch.object(social_apply, "load_json", return_value=[proposal]), \
             patch.object(social_apply, "save_json"), \
             patch.object(social_apply, "send_telegram_resilient"), \
             patch.object(social_apply, "apply_social_proposal", apply_mock):
            social_apply.main()

    def test_skips_when_target_platform_is_not_selected(self):
        apply_mock = MagicMock()
        self._run(["tiktok"], "instagram", apply_mock)
        apply_mock.assert_not_called()

    def test_applies_when_target_platform_is_selected(self):
        apply_mock = MagicMock(return_value=("applied", "ok"))
        self._run(["instagram", "tiktok"], "instagram", apply_mock)
        apply_mock.assert_called_once()

    def test_empty_selection_applies_all(self):
        apply_mock = MagicMock(return_value=("applied", "ok"))
        self._run([], "instagram", apply_mock)
        apply_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
