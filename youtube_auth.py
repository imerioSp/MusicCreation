#!/usr/bin/env python3
"""Rigenera un refresh token OAuth YouTube (canale itphonk o spim).

Uso (Termux / locale):
  pkg install python
  pip install google-auth-oauthlib
  export YT_CLIENT_ID="..."
  export YT_CLIENT_SECRET="..."
  python youtube_auth.py --channel itphonk

Nota: se la OAuth consent screen in Google Cloud è in modalità "Testing",
i refresh token scadono dopo ~7 giorni. Per uso stabile mettila su "Published".
"""

from __future__ import annotations

import argparse
import os
import sys

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def build_client_config(client_id: str, client_secret: str) -> dict:
    return {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost", "urn:ietf:wg:oauth:2.0:oob"],
        }
    }


def _read_env_or_prompt(name: str, prompt_label: str) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    # prompt senza echo non necessario (non è il secret del token); usiamo input semplice
    # ma non stampiamo il valore.
    value = input(prompt_label).strip()
    return value


def run_oauth_flow(*, client_id: str, client_secret: str) -> str:
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(build_client_config(client_id, client_secret), SCOPES)
    try:
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    except Exception:
        # Fallback: link manuale (console) se il server locale non è disponibile.
        auth_url, _ = flow.authorization_url(prompt="consent", access_type="offline")
        print("Apri questo URL nel browser e autorizza l'accesso:", file=sys.stderr)
        print(auth_url, file=sys.stderr)
        code = input("Incolla qui il codice di autorizzazione: ").strip()
        flow.fetch_token(code=code)
        creds = flow.credentials

    refresh_token = (getattr(creds, "refresh_token", "") or "").strip()
    if not refresh_token:
        raise RuntimeError(
            "Nessun refresh_token ricevuto. Rimuovi l'accesso dell'app dal tuo account Google e riprova, "
            "oppure verifica che il consenso sia stato completato con access_type=offline."
        )
    return refresh_token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera un nuovo refresh token OAuth YouTube.")
    parser.add_argument("--channel", choices=["itphonk", "spim"], default="itphonk", help="Canale target (default: itphonk)")
    args = parser.parse_args(argv)

    channel = args.channel.strip().lower()
    client_id = _read_env_or_prompt("YT_CLIENT_ID", "YT_CLIENT_ID: ")
    client_secret = _read_env_or_prompt("YT_CLIENT_SECRET", "YT_CLIENT_SECRET: ")
    if not client_id or not client_secret:
        print("Errore: YT_CLIENT_ID e YT_CLIENT_SECRET sono obbligatori.", file=sys.stderr)
        return 2

    refresh_token = run_oauth_flow(client_id=client_id, client_secret=client_secret)
    label = "ItPhonk" if channel == "itphonk" else "spim"
    print(f"=== NUOVO REFRESH TOKEN ({label}) ===")
    print(refresh_token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
