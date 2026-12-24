#!/usr/bin/env python3
"""Migrazione una tantum dei file di stato personali fuori dal repository.

``curators_history.json`` era committato e contiene email reali di terzi. Questo
script copia i file personali ancora presenti nella radice del repo in una
cartella privata (default ``.state-private``, ignorata da git) e, su richiesta,
produce il blob cifrato da mettere nella cache privata del workflow.

Non cancella nulla: dopo la copia il file tracciato viene rimosso dal repo con
``git rm --cached <file>`` (la copia locale resta, ma ignorata).

Uso::

    python scripts/migrate_personal_state.py
    STATE_ENCRYPTION_KEY=... python scripts/migrate_personal_state.py \
        --encrypt-out gmail-digest-state.enc
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import state_cache  # noqa: E402

# File di stato che erano tracciati e contengono dati personali di terzi.
TRACKED_PERSONAL_STATE = ("curators_history.json",)
DEFAULT_PRIVATE_DIR = ".state-private"


def migrate(
    source_dir: str | Path = ".",
    dest_dir: str | Path = DEFAULT_PRIVATE_DIR,
    encrypt_out: str | Path | None = None,
) -> list[str]:
    """Copia i file personali in ``dest_dir`` e opzionalmente li cifra.

    Restituisce i nomi migrati. Non sovrascrive una copia privata già presente
    (la versione privata è quella aggiornata) e non elimina l'originale.
    """
    source = Path(source_dir)
    dest = Path(dest_dir)
    if not dest.is_absolute():
        dest = source / dest
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)

    copied: list[str] = []
    for name in TRACKED_PERSONAL_STATE:
        src = source / name
        if not src.is_file():
            continue
        target = dest / name
        if not target.exists():
            tmp = target.with_name(f".{target.name}.tmp")
            shutil.copyfile(src, tmp)
            os.chmod(tmp, 0o600)
            tmp.replace(target)
        copied.append(name)

    if encrypt_out and copied:
        state_cache.pack([dest / name for name in copied], encrypt_out)

    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(ROOT), help="cartella del repo (default: radice)")
    parser.add_argument("--dest", default=DEFAULT_PRIVATE_DIR, help="cartella privata locale")
    parser.add_argument(
        "--encrypt-out",
        default=None,
        help=f"blob cifrato da creare (richiede {state_cache.KEY_ENV})",
    )
    args = parser.parse_args(argv)

    try:
        names = migrate(args.source, args.dest, args.encrypt_out)
    except state_cache.StateCryptoError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2

    if not names:
        print("[i] Nessun file personale da migrare: già fuori dal repo.")
        return 0

    print(f"[+] Copiati in {args.dest}: {', '.join(names)}")
    if args.encrypt_out:
        print(f"[+] Blob cifrato creato: {args.encrypt_out}")
    for name in names:
        print(f"    Poi: git rm --cached {name}")
    print("    La copia locale resta in %s, ignorata da git." % args.dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
