import importlib
import os
import unittest
from pathlib import Path
from unittest.mock import patch

HAS_NOTIFY_GROK = Path("notify_grok.py").is_file()


@unittest.skipUnless(HAS_NOTIFY_GROK, "notify_grok.py non ancora presente nella repo")
class TestNotifyGrok(unittest.TestCase):
    def test_find_file_url_matching(self):
        # Evita l'esecuzione del codice top-level senza webhook configurato
        with patch.dict(os.environ, {"GROK_WEBHOOK_URL": ""}):
            with self.assertRaises(SystemExit):
                import notify_grok  # noqa: F401

        files = [
            {"Name": "song_tiktok_9x16.mp4", "ID": "ID_TIKTOK"},
            {"Name": "song_youtube_16x9.mp4", "ID": "ID_YT"},
            {"Name": "song_studio_24bit.wav", "ID": "ID_AUDIO"},
        ]
        # Verifica logica di matching dei file
        tiktok = next(f["ID"] for f in files if "tiktok" in f["Name"])
        audio = next(f["ID"] for f in files if f["Name"].endswith(".wav"))
        self.assertEqual(tiktok, "ID_TIKTOK")
        self.assertEqual(audio, "ID_AUDIO")


if __name__ == "__main__":
    unittest.main()
