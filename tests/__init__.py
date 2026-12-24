"""Suite di test. Imposta un ambiente neutro e fittizio (nessun dato reale)."""
import os

from tests.support._ai_guard import install_ai_guard

install_ai_guard()

for _name, _value in {
    "BOT_REPO": "example-owner/MusicCreation",
    "STATE_REPO": "example-owner/MusicCreation-state",
    "IDEMPOTENCY_ALLOW_LOCAL": "1",
}.items():
    os.environ.setdefault(_name, _value)
