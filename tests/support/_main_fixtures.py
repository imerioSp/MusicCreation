"""Fixture condivise per i test che importano ``main``.

Centralizza l'ambiente minimo e un file MP4 fittizio valido per gli upload,
così i moduli ``test_main_*.py`` non duplicano setup fragile.
"""
import tempfile
from pathlib import Path

try:
    from ._test_env import install_test_env
except ImportError:
    from tests.support._test_env import install_test_env

install_test_env()

import main as m  # noqa: E402

_DUMMY_MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

_DUMMY_MP4_DIR = tempfile.TemporaryDirectory()
DUMMY_MP4_PATH = str(Path(_DUMMY_MP4_DIR.name) / "fake.mp4")
Path(DUMMY_MP4_PATH).write_bytes(_DUMMY_MP4_BYTES)


def make_dummy_mp4(directory=None):
    """Crea un MP4 fittizio minimo e ne restituisce il percorso.

    Senza ``directory`` usa il file condiviso a livello di modulo.
    """
    if directory is None:
        return DUMMY_MP4_PATH
    path = Path(directory) / "fake.mp4"
    path.write_bytes(_DUMMY_MP4_BYTES)
    return str(path)
