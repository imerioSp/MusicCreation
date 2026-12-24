"""Persistenza privata e cifrata dei file di stato con dati personali.

I file di stato runtime (``curators_history.json``, ``subscriptions.json``,
``distrokid_processed.json``, ``gmail_digest_checkpoint.json``,
``pending_emails.json``, ``pending_unsubscribes.json``) contengono dati
personali o finanziari e non devono mai essere committati né salvati in chiaro
nella cache di GitHub Actions. Questo modulo li raccoglie in un unico payload
JSON cifrato con Fernet (AES-128-CBC + HMAC-SHA256, autenticato) usando la chiave
letta da ``STATE_ENCRYPTION_KEY``.

Uso da riga di comando::

    python state_cache.py pack --out gmail-digest-state.enc subscriptions.json
    python state_cache.py unpack --in gmail-digest-state.enc

``pack`` unisce il contenuto al blob già presente (se decifrabile con la stessa
chiave), così workflow diversi possono aggiornare solo i propri file senza
perdere gli altri. ``unpack`` scrive in ``STATE_DIR`` (default: radice).

La chiave non viene mai stampata. Se manca, il modulo si rifiuta di leggere o
scrivere (fail closed): meglio perdere la persistenza che esporre i dati.

La chiave deve essere una chiave Fernet, generabile con::

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Conservala in un secret GitHub (idealmente in un Environment protetto), mai in
un file committato. Il formato del blob è versionato (``BLOB_VERSION``, oggi 2,
allineato al prefisso cache ``gmail-digest-state-v2-``): una rotazione della
chiave rende illeggibili i blob vecchi finché non vengono eliminati.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

import state_paths

KEY_ENV = "STATE_ENCRYPTION_KEY"
BLOB_VERSION = 2


class StateCryptoError(RuntimeError):
    """Chiave assente/non valida o payload cifrato non autentico."""


def get_encryption_key() -> str:
    """Restituisce la chiave Fernet da ``STATE_ENCRYPTION_KEY`` o solleva."""
    raw = str(os.environ.get(KEY_ENV) or "").strip()
    if not raw:
        raise StateCryptoError(
            f"{KEY_ENV} non impostata: rifiuto di leggere o scrivere stato personale in chiaro"
        )
    return raw


def is_encryption_configured() -> bool:
    """True se la chiave è presente e ha la forma di una chiave Fernet."""
    try:
        Fernet(get_encryption_key().encode("utf-8"))
    except (StateCryptoError, ValueError):
        return False
    return True


def _fernet() -> Fernet:
    key = get_encryption_key()
    try:
        return Fernet(key.encode("utf-8"))
    except ValueError as exc:
        raise StateCryptoError(
            f"{KEY_ENV} non è una chiave Fernet valida (attesa stringa urlsafe base64 di 44 caratteri)"
        ) from exc


def _atomic_write(path: Path, data: bytes) -> None:
    """Scrive ``data`` in modo atomico, con permessi 0600 e fsync su file e cartella."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        # fsync della cartella non supportato ovunque: il rename resta atomico.
        pass


def encrypt_bytes(payload: bytes) -> bytes:
    """Cifra ``payload`` con la chiave configurata."""
    return _fernet().encrypt(payload)


def decrypt_bytes(token: bytes) -> bytes:
    """Decifra ``token``; solleva se la chiave è errata o il blob è manomesso."""
    try:
        return _fernet().decrypt(token)
    except InvalidToken as exc:
        raise StateCryptoError(
            "payload cifrato non valido: chiave errata, blob manomesso o non autentico"
        ) from exc


def _read_document(blob: Path) -> dict:
    """Legge, decifra e valida un blob. Restituisce il documento completo."""
    raw = decrypt_bytes(blob.read_bytes())
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StateCryptoError("payload decifrato non è JSON valido") from exc

    if not isinstance(document, dict) or document.get("version") != BLOB_VERSION:
        raise StateCryptoError(f"versione payload non supportata (attesa {BLOB_VERSION})")
    files = document.get("files")
    if not isinstance(files, dict):
        raise StateCryptoError("payload senza sezione files")
    for name, content in files.items():
        if not isinstance(name, str) or Path(name).name != name:
            raise StateCryptoError(f"nome file non sicuro nel payload: {name!r}")
        if not state_paths.is_state_file(name):
            raise StateCryptoError(f"file di stato non riconosciuto nel payload: {name}")
        if not isinstance(content, str):
            raise StateCryptoError(f"contenuto non testuale per {name}")
    return document


def pack(files: list[str | os.PathLike], out: str | os.PathLike) -> list[str]:
    """Cifra i file esistenti indicati dentro ``out``. Restituisce i nomi nel blob.

    I file mancanti vengono saltati. Se ``out`` esiste ed è decifrabile con la
    chiave corrente, il suo contenuto viene preservato e aggiornato: un workflow
    può salvare solo i propri file senza cancellare quelli degli altri.
    """
    out_path = Path(out)
    payload: dict[str, str] = {}
    if out_path.is_file():
        payload.update(_read_document(out_path)["files"])

    for item in files:
        path = Path(item)
        if not path.is_file():
            continue
        name = path.name
        if not state_paths.is_state_file(name):
            raise StateCryptoError(f"file di stato non riconosciuto: {name}")
        payload[name] = path.read_text(encoding="utf-8")

    if not payload:
        if out_path.exists():
            out_path.unlink()
        return []

    document = {"version": BLOB_VERSION, "files": payload}
    token = encrypt_bytes(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    _atomic_write(out_path, token)
    return sorted(payload)


def unpack(blob: str | os.PathLike, dest: str | os.PathLike | None = None) -> list[str]:
    """Decifra ``blob`` e riscrive i file di stato in ``dest`` (default ``STATE_DIR``).

    Se il blob non esiste (nessuna cache) è un no-op. Tutti i nomi vengono
    validati prima di scrivere: un payload manomesso non lascia un ripristino
    parziale. Restituisce i nomi scritti.
    """
    blob_path = Path(blob)
    if not blob_path.is_file():
        return []

    files = _read_document(blob_path)["files"]
    dest_dir = Path(dest) if dest is not None else state_paths.get_state_dir()
    for name, content in files.items():
        _atomic_write(dest_dir / name, content.encode("utf-8"))
    return sorted(files)


def validate(blob: str | os.PathLike) -> list[str]:
    """Verifica che ``blob`` sia decifrabile e valido senza scrivere file.

    Restituisce i nomi contenuti; lista vuota se il blob non esiste. Usato per
    validare un seed prima di metterlo nella cache.
    """
    blob_path = Path(blob)
    if not blob_path.is_file():
        return []
    return sorted(_read_document(blob_path)["files"])


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persistenza cifrata dei file di stato personali")
    sub = parser.add_subparsers(dest="command", required=True)

    pack_cmd = sub.add_parser("pack", help="cifra i file di stato in un blob")
    pack_cmd.add_argument("--out", required=True, help="blob cifrato di destinazione")
    pack_cmd.add_argument("files", nargs="*", help="file di stato da includere")

    unpack_cmd = sub.add_parser("unpack", help="decifra un blob nei file di stato")
    unpack_cmd.add_argument("--in", dest="blob", required=True, help="blob cifrato da leggere")
    unpack_cmd.add_argument("--dest", default=None, help="cartella di destinazione (default: STATE_DIR)")

    validate_cmd = sub.add_parser("validate", help="verifica un blob senza scrivere file")
    validate_cmd.add_argument("--in", dest="blob", required=True, help="blob cifrato da validare")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "pack":
            names = pack(args.files, args.out)
            if names:
                print(f"[+] Stato cifrato salvato in {Path(args.out).name}: {', '.join(names)}")
            else:
                print("[i] Nessun file di stato da cifrare.")
        else:
            if args.command == "validate":
                names = validate(args.blob)
                print(f"[+] Blob valido: {', '.join(names)}" if names else "[i] Nessun blob da validare.")
            else:
                names = unpack(args.blob, args.dest)
                if names:
                    print(f"[+] Stato ripristinato da {Path(args.blob).name}: {', '.join(names)}")
                else:
                    print("[i] Nessun blob da ripristinare (primo run).")
    except StateCryptoError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
