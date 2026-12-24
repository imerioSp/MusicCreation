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
            json.dumps([{"id": "idea_partial", "title": "Partial", "channel": "Channel B"}]),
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

    def _run_capture(self, yt_outcomes, buf_outcomes, hfile):
        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        with patch("smart_release_launcher.send_telegram_resilient"), \
             patch("smart_release_launcher.yac.get_youtube_service", return_value=None), \
             patch("smart_release_launcher._schedule_youtube_videos", return_value=yt_outcomes) as m_yt, \
             patch("smart_release_launcher._schedule_buffer_channels", return_value=buf_outcomes) as m_buf:
            res = srl.launch_smart_release("idea_partial", history_path=str(hfile), now_utc=now)
        return res, m_yt, m_buf

    def test_platform_states_error_wins_on_same_platform(self):
        states = srl._platform_states(
            [
                srl._outcome(True, "prima ok", platform="youtube"),
                srl._outcome(False, "poi errore", platform="youtube"),
            ],
            at="2026-12-03T12:00:00Z",
        )
        self.assertEqual(states["youtube"]["state"], "error")
        self.assertIn("prima ok", states["youtube"]["detail"])
        self.assertIn("poi errore", states["youtube"]["detail"])

    def test_partial_release_persists_platform_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            res, _, _ = self._run_capture(
                [srl._outcome(True, "YT programmato", platform="youtube")],
                [srl._outcome(False, "Buffer errore", platform="instagram")],
                hfile,
            )
            self.assertFalse(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))[0]
            self.assertEqual(saved["release_status"], "partial")
            self.assertEqual(saved["release_platforms"]["youtube"]["state"], "ok")
            self.assertEqual(saved["release_platforms"]["instagram"]["state"], "error")
            self.assertNotIn("release_launched_at", saved)

    def test_retry_after_partial_skips_platforms_already_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            self._run_capture(
                [srl._outcome(True, "YT programmato", platform="youtube")],
                [srl._outcome(False, "Buffer errore", platform="instagram")],
                hfile,
            )
            res, m_yt, m_buf = self._run_capture(
                [srl._outcome(True, "YT già ok", platform="youtube")],
                [srl._outcome(True, "Buffer programmato", platform="instagram")],
                hfile,
            )
            self.assertEqual(m_yt.call_args.kwargs["skip_platforms"], {"youtube"})
            self.assertEqual(m_buf.call_args.kwargs["skip_services"], {"youtube"})
            self.assertTrue(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))[0]
            self.assertEqual(saved["release_status"], "published")
            self.assertIn("release_launched_at", saved)

    def test_all_ok_marks_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            res, _, _ = self._run_capture(
                [srl._outcome(True, "YT ok", platform="youtube")],
                [srl._outcome(True, "Buffer ok", platform="instagram")],
                hfile,
            )
            self.assertTrue(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))[0]
            self.assertEqual(saved["release_status"], "published")
            self.assertEqual(res["release_status"], "published")

    def test_all_error_marks_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = self._history(tmp)
            res, _, _ = self._run_capture(
                [srl._outcome(False, "YT errore", platform="youtube")],
                [srl._outcome(False, "Buffer errore", platform="instagram")],
                hfile,
            )
            self.assertFalse(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))[0]
            self.assertEqual(saved["release_status"], "error")


if __name__ == "__main__":
    unittest.main()
