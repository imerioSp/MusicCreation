"""Ambiente minimo condiviso per i test unitari.

Centralizza le variabili d'ambiente fittizie ripetute da molte suite, così i
singoli file di test non devono più duplicare decine di
``os.environ.setdefault``. I valori sono volutamente innocui e non abilitano
chiamate reali a servizi esterni.
"""
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERCEL_BOT_DIR = REPO_ROOT / "vercel_bot"

_DEFAULT_TEST_ENV = {
    "TESTING": "1",
    "OPENCODE_LLM_ROUTER": "0",
    "GOOGLE_API_KEY": "test-key",
    "TELEGRAM_TOKEN": "123456:TESTTOKEN",
    "TELEGRAM_CHAT_ID": "999999",
    # I test chiamano /api/webhook senza secret: opt-out esplicito, solo test.
    "ALLOW_INSECURE_WEBHOOK": "1",
    "GMAIL_CLIENT_ID": "test-cid",
    "GMAIL_CLIENT_SECRET": "test-csec",
    "MAIL_ID": "m_test_1",
    "UNSUB_ID": "u_test_1",
    "GITHUB_TOKEN": "ghp_test",
    "ALLOWED_USER_ID": "42",
    "YT_CLIENT_ID": "cid",
    "YT_CLIENT_SECRET": "csec",
    "YT_REFRESH_TOKEN_CHANNEL_B": "rt_itp",
    "YT_REFRESH_TOKEN_CHANNEL_A": "rt_channel_a",
}


def _setdefault_non_empty(key: str, value: str) -> None:
    """Imposta la variabile solo se assente o vuota.

    Molti runner CI esportano i segreti come stringhe vuote
    (es. ``TELEGRAM_TOKEN=``): ``setdefault`` le considererebbe già
    configurate e lascerebbe i test senza credenziali fittizie. Qui un
    valore vuoto viene trattato come non impostato.
    """
    if not os.environ.get(key):
        os.environ[key] = value


def install_test_env(extra=None) -> None:
    """Imposta le variabili d'ambiente minime per i test.

    Non sovrascrive valori già configurati dall'ambiente o da altri helper,
    ma considera "mancanti" anche le variabili presenti ma vuote: alcune CI
    esportano ``TELEGRAM_TOKEN=""`` e con un semplice ``setdefault`` i moduli
    leggerebbero stringhe vuote facendo fallire i test in modo spurio.
    ``extra`` permette di aggiungere variabili specifiche di una singola suite.
    """
    def _set_if_missing(key: str, value: str) -> None:
        if not os.environ.get(key, "").strip():
            os.environ[key] = value

    for key, value in _DEFAULT_TEST_ENV.items():
        _set_if_missing(key, value)
    if extra:
        for key, value in extra.items():
            _set_if_missing(key, value)


def ensure_vercel_bot_on_path() -> None:
    """Rende importabile il pacchetto ``api`` di ``vercel_bot``."""
    path = str(VERCEL_BOT_DIR)
    if path not in sys.path:
        sys.path.insert(0, path)
