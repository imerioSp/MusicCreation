import ast
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MOVIEPY_NAMES = ("AudioFileClip", "VideoClip")


class TestMoviepyImportCompatibility(unittest.TestCase):
    """Smoke test: l'API moviepy usata dal progetto deve restare importabile."""

    def test_audio_file_clip_is_importable(self):
        from moviepy import AudioFileClip

        self.assertTrue(callable(AudioFileClip))

    def test_video_clip_is_importable(self):
        from moviepy import VideoClip

        self.assertTrue(callable(VideoClip))

    def test_main_imports_expected_moviepy_classes(self):
        self._assert_module_imports("main.py")

    def test_lyric_visualizer_imports_expected_moviepy_classes(self):
        self._assert_module_imports("lyric_visualizer.py")

    def _assert_module_imports(self, filename):
        tree = ast.parse((REPO_ROOT / filename).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "moviepy":
                imported.update(alias.name for alias in node.names)
        missing = [name for name in MOVIEPY_NAMES if name not in imported]
        self.assertEqual(
            missing,
            [],
            f"{filename} deve importare {MOVIEPY_NAMES} da moviepy",
        )


if __name__ == "__main__":
    unittest.main()
