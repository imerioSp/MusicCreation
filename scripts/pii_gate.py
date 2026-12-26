#!/usr/bin/env python3
"""Gate anti-PII: fallisce se nel repo compaiono email reali o termini riservati.

I termini riservati (brand, nomi, handle) NON sono scritti nel codice: arrivano
dalla variabile PII_DENYLIST (separati da virgola o newline). Nell'output non
compaiono mai i valori trovati, solo file e riga.
"""

import os
import re
import subprocess
import sys

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
_ALLOWED_DOMAINS = (
    "example.com", "example.org", "example.net", "example.test", "test.com",
    "x.com", "y.com", "a.com", "b.com", "shop.com", "domain.com", "email.com",
    "users.noreply.github.com", "github.com", "iam.gserviceaccount.com",
    "b.it",
)
_ALLOWED_SUFFIXES = (".example", ".test", ".invalid", ".local", ".png", ".jpg")
_SKIP = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".ico", ".wav", ".mp3", ".mp4",
         ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".lock", "package-lock.json")


def is_allowed_email(domain: str) -> bool:
    domain = domain.lower()
    return (domain in _ALLOWED_DOMAINS
            or any(domain.endswith("." + d) for d in _ALLOWED_DOMAINS)
            or domain.endswith(_ALLOWED_SUFFIXES))


def denylist() -> list:
    raw = os.environ.get("PII_DENYLIST", "")
    return [t.strip().lower() for t in re.split(r"[,\n]", raw) if len(t.strip()) >= 3]


def scan_text(text: str, terms: list, check_emails: bool = True) -> list:
    """Ritorna [(riga, tipo)] senza includere il valore trovato."""
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        if check_emails and any(
            not is_allowed_email(m.group(1)) and "://" not in line[max(0, m.start()-12):m.start()]
            for m in _EMAIL_RE.finditer(line)
        ):
            hits.append((number, "email"))
        low = line.lower()
        if any(term in low for term in terms):
            hits.append((number, "denylist"))
    return hits


def tracked_files() -> list:
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True, timeout=60)
    return [p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def main() -> int:
    terms = denylist()
    failures = 0
    for path in tracked_files():
        if path.lower().endswith(_SKIP) or not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        # Anche tests/ e web/ vengono controllati: restano ammessi solo i domini di esempio.
        check_emails = True
        for number, kind in scan_text(text, terms, check_emails):
            failures += 1
            print(f"{path}:{number}: possibile {kind}")
    screenshot_dirs = ("web/docs/screenshots/", "docs/screenshots/")
    for path in tracked_files():
        low = path.lower()
        if low.startswith(screenshot_dirs) and low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            failures += 1
            print(f"{path}: screenshot binario da revisionare prima del commit")
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
        capture_output=True, check=True, timeout=60,
    )
    for path in [p for p in untracked.stdout.decode("utf-8", "replace").split("\0") if p]:
        low = path.lower()
        if low.startswith(screenshot_dirs) and low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            failures += 1
            print(f"{path}: screenshot binario non tracciato da revisionare")
    if failures:
        print(f"Gate anti-PII fallito: {failures} occorrenze.")
        return 1
    print("Gate anti-PII superato.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
