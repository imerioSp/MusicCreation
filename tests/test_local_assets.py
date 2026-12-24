"""Test di main.py --audio/--cover (asset già pronti, nessuna chiamata AI)."""
import math
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from unittest.mock import MagicMock, patch

import imageio_ffmpeg
from PIL import Image

import local_assets
import main


def _write_tone(path, seconds=4, rate=44100):
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"".join(
            struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate * seconds)
        ))


def _loudness(path):
    proc = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", path, "-af", "ebur128", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )
    values = [line.split()[1] for line in proc.stderr.splitlines() if line.strip().startswith("I:")]
    return float(values[-1])


class TestLocalAssets(unittest.TestCase):
    def test_master_is_24_bit_at_minus_12_lufs(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = os.path.join(tmp, "in.wav"), os.path.join(tmp, "out.wav")
            _write_tone(source)
            local_assets.master_to_wav(source, target)
            with open(target, "rb") as handle:
                header = handle.read(64)
            self.assertEqual(struct.unpack("<H", header[34:36])[0], 24)
            self.assertAlmostEqual(_loudness(target), local_assets.MASTER_LUFS, delta=1.0)

    def test_cover_is_cropped_to_3000_square(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = os.path.join(tmp, "in.png"), os.path.join(tmp, "out.jpg")
            Image.new("RGB", (640, 360), "red").save(source)
            local_assets.prepare_cover(source, target)
            with Image.open(target) as image:
                self.assertEqual(image.size, (3000, 3000))

    def test_cover_rejects_disallowed_format_and_oversize(self):
        with tempfile.TemporaryDirectory() as tmp:
            gif = os.path.join(tmp, "fake.png")
            Image.new("RGB", (10, 10)).save(gif, "GIF")
            with self.assertRaises(ValueError):
                local_assets.open_untrusted_image(gif)
            png = os.path.join(tmp, "big.png")
            Image.new("RGB", (20, 20)).save(png)
            with patch.object(local_assets, "MAX_IMAGE_PIXELS", 100), self.assertRaises(ValueError):
                local_assets.open_untrusted_image(png)


class TestAssetsCli(unittest.TestCase):
    def test_audio_flow_skips_ai_generation_and_does_not_upload_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = os.path.join(tmp, "my_song.wav")
            _write_tone(audio, seconds=1)
            with patch.object(main, "OUTPUT_DIR", tmp), patch.object(main, "client", None), \
                    patch.object(main, "phase_4_generate_music_lyria") as lyria, \
                    patch.object(main, "phase_5_create_promo_videos", return_value=["v.mp4"]) as videos, \
                    patch.object(main, "phase_5b_create_thumbnails", return_value={}), \
                    patch.object(main, "phase_6_upload_youtube") as upload, \
                    patch.object(main, "_USAGE", MagicMock()):
                main.main(["--audio", audio])
            lyria.assert_not_called()
            upload.assert_not_called()
            cover, wav = videos.call_args.args[0], videos.call_args.args[1]
            self.assertTrue(cover.endswith("my_song_cover.jpg") and os.path.isfile(cover))
            self.assertTrue(wav.endswith("my_song_studio_24bit.wav") and os.path.isfile(wav))

    def test_upload_flag_requests_a_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = os.path.join(tmp, "a.mp3")
            open(audio, "wb").close()
            with patch.object(main, "OUTPUT_DIR", tmp), patch.object(main, "client", None), \
                    patch.object(local_assets, "master_to_wav", return_value="a.wav"), \
                    patch.object(main, "phase_5_create_promo_videos", return_value=["v.mp4"]), \
                    patch.object(main, "phase_5b_create_thumbnails", return_value={}), \
                    patch.object(main, "phase_6_upload_youtube") as upload, \
                    patch.object(main, "_USAGE", MagicMock()):
                main.main(["--audio", audio, "--upload"])
            self.assertTrue(upload.call_args.kwargs["draft"])

    def test_cover_without_audio_is_rejected(self):
        with self.assertRaises(SystemExit):
            main.main(["--cover", "x.png"])


if __name__ == "__main__":
    unittest.main()
