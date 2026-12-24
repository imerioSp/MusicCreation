#!/usr/bin/env python3
"""Sincronizza i JSON di stato con un repository privato (``STATE_REPO``), solo stdlib.

Uso:
    python3 scripts/state_repo.py pull [file ...]
    python3 scripts/state_repo.py push [file ...]

Variabili: ``STATE_REPO`` (owner/nome, repository privato), ``STATE_REPO_TOKEN``
(o ``GH_TOKEN``) con permesso Contents, ``STATE_DIR`` (cartella locale opzionale).
Un file assente nel repository di stato non è un errore. Senza ``STATE_REPO``
il comando non fa nulla.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from merge_state_json import merge_state_data  # noqa: E402

API = "https://api.github.com"
MANIFEST = ".state-private/manifest.json"


def _state_names() -> list[str]:
    from state_paths import STATE_FILE_NAMES

    return sorted(STATE_FILE_NAMES)


def _local_path(name: str) -> Path:
    directory = str(os.environ.get("STATE_DIR") or "").strip()
    return Path(directory) / name if directory else Path(name)


def _request(method: str, url: str, payload: dict | None = None) -> tuple[int, dict]:
    token = str(os.environ.get("STATE_REPO_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("STATE_REPO_TOKEN (o GH_TOKEN) mancante: impossibile accedere a STATE_REPO.")
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "MusicCreation-state-sync",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - host fisso
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}


def _fetch(repo: str, name: str) -> tuple[str, str | None]:
    """Ritorna (testo, sha) del file remoto; ("", None) se assente."""
    status, data = _request("GET", f"{API}/repos/{repo}/contents/{name}")
    if status == 404:
        return "", None
    if status != 200:
        raise RuntimeError(f"Lettura stato fallita per {name}: HTTP {status}")
    content = data.get("content") or ""
    if not content and data.get("sha"):
        status, blob = _request("GET", f"{API}/repos/{repo}/git/blobs/{data['sha']}")
        if status != 200:
            raise RuntimeError(f"Lettura stato fallita per {name}: HTTP {status}")
        content = blob.get("content") or ""
    return base64.b64decode(content).decode("utf-8"), data.get("sha")


def _ensure_private(repo: str) -> None:
    status, data = _request("GET", f"{API}/repos/{repo}")
    if status != 200 or not data.get("private"):
        raise RuntimeError("STATE_REPO deve esistere ed essere privato.")


def _load_manifest() -> dict:
    try:
        return json.loads(Path(MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_manifest(manifest: dict) -> None:
    Path(MANIFEST).parent.mkdir(parents=True, exist_ok=True)
    Path(MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")


def pull(repo: str, names: list[str]) -> None:
    manifest = _load_manifest()
    for name in names:
        text, sha = _fetch(repo, name)
        if sha is None:
            continue
        target = _local_path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        manifest[name] = sha
    _save_manifest(manifest)


def push(repo: str, names: list[str], retries: int = 3) -> None:
    manifest = _load_manifest()
    for name in names:
        source = _local_path(name)
        if not source.is_file():
            continue
        local_text = source.read_text(encoding="utf-8")
        for attempt in range(retries):
            remote_text, sha = _fetch(repo, name)
            text = local_text
            if remote_text == local_text:
                break
            if sha is not None and sha != manifest.get(name):
                ok, merged = merge_state_data(name, None, json.loads(remote_text), json.loads(local_text))
                if ok:
                    text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
            payload = {
                "message": f"Update {name}",
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            }
            if sha:
                payload["sha"] = sha
            status, data = _request("PUT", f"{API}/repos/{repo}/contents/{name}", payload)
            if status in (200, 201):
                manifest[name] = (data.get("content") or {}).get("sha")
                break
            if status not in (409, 422) or attempt == retries - 1:
                raise RuntimeError(f"Scrittura stato fallita per {name}: HTTP {status}")
    _save_manifest(manifest)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in ("pull", "push"):
        print("Uso: state_repo.py pull|push [file ...]", file=sys.stderr)
        return 2
    repo = str(os.environ.get("STATE_REPO") or "").strip()
    if not repo:
        print("STATE_REPO non configurato: nessuna sincronizzazione dello stato.")
        return 0
    _ensure_private(repo)
    names = [Path(n).name for n in args[1:]] or _state_names()
    (pull if args[0] == "pull" else push)(repo, names)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
