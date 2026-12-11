"""Regressione P0: la release non deve essere marcata lanciata se una parte fallisce.

Il marker ``release_launched_at`` blocca i retry, quindi va scritto solo quando
tutte le azioni sono andate a buon fine.
"""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import smart_release_launcher as srl


class TestSmartReleaseOutcome(unittest.TestCase):
    def _run(self, yt_outcomes, buf_outcomes, hfile):
        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        with patch("smart_release_launcher.send_telegram_resilient"), \
             patch("smart_release_launcher.yac.get_youtube_service", return_value=None), \
             patch("smart_release_launcher._schedule_youtube_videos", return_value=yt_outcomes), \
             patch("smart_release_launcher._schedule_buffer_channels", return_value=buf_outcomes):
            return srl.launch_smart_release("idea_partial", history_path=str(hfile), now_utc=now)

    def _history(self, tmp):
        hfile = Path(tmp) / "history.json"
        hfile.write_text(
            json.dumps([{"id": "idea_partial", "title": "Partial", "channel": "ItPhonk"}]),
            encoding="utf-8",
        )
        return hfile

    def test_partial_failure_is_not_marked_launched(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            res = self._run(
                [srl._outcome(True, "YT programmato")],
                [srl._outcome(False, "Buffer errore")],
                hfile,
            )
            self.assertFalse(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertNotIn("release_launched_at", saved[0])

    def test_retry_after_partial_failure_can_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            self._run([srl._outcome(False, "YT errore")], [srl._outcome(False, "Buffer errore")], hfile)
            res = self._run([srl._outcome(True, "YT programmato")], [srl._outcome(True, "Buffer programmato")], hfile)
            self.assertTrue(res["ok"])
            self.assertFalse(res["already_launched"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertIn("release_launched_at", saved[0])


if __name__ == "__main__":
    unittest.main()
