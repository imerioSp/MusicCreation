#!/usr/bin/env python3
"""Copia gli esempi anonimizzati dei file di stato quando il file reale manca.

Uso: ``python scripts/init_state_files.py subscriptions.json distrokid_processed.json``

Il file ``<nome>.example.json`` è tracciato nel repo; ``<nome>.json`` è
ignorato da git perché contiene dati runtime (potenzialmente personali).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _safe_target(name: str) -> Path:
    """Risolve ``name`` dentro la radice del repo, rifiutando path esterni."""
    candidate = (ROOT / name).resolve()
    if candidate == ROOT or ROOT not in candidate.parents:
        raise ValueError(f"Percorso fuori dal repository: {name}")
    return candidate


def seed(name: str) -> bool:
    """Crea ``name`` dall'esempio se assente. True se il file esiste alla fine."""
    try:
        target = _safe_target(name)
    except ValueError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return False
    if target.exists():
        return True
    example = target.with_name(f"{target.name}.example.json")
    if not example.exists():
        print(f"[!] Esempio mancante: {example.name}", file=sys.stderr)
        return False
    tmp = target.with_name(f".{target.name}.tmp")
    shutil.copyfile(example, tmp)
    os.replace(tmp, target)
    print(f"[+] Creato {target.name} da {example.name}")
    return True


def main(argv: list[str]) -> int:
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    names = argv or ["subscriptions.json", "distrokid_processed.json"]
    return 0 if all(seed(name) for name in names) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
