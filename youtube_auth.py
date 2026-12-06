import argparse
import getpass
import os

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
YT_UPLOAD_SCOPE = SCOPES[0]
YT_OAUTH_REDIRECT_URI_DEFAULT = "https://music-creation-psi.vercel.app/yt-auth/callback"
ALLOWED_YT_CHANNELS = ("itphonk", "spim")


def _get_env_or_prompt(name: str, secret: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    prompt = f"{name}: "
    entered = getpass.getpass(prompt) if secret else input(prompt)
    return entered.strip()


def build_client_config(client_id: str, client_secret: str) -> dict:
    return {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }


def build_web_client_config(client_id: str, client_secret: str, redirect_uri: str) -> dict:
    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }


def _normalize_channel(value: str) -> str:
    return str(value or "").strip().lower()


def is_allowed_channel(channel: str) -> bool:
    return _normalize_channel(channel) in ALLOWED_YT_CHANNELS


def env_name_for_channel_refresh_token(channel: str) -> str:
    ch = _normalize_channel(channel)
    if ch not in ALLOWED_YT_CHANNELS:
        raise ValueError(f"Canale non supportato: {channel!r}")
    return f"YT_REFRESH_TOKEN_{ch.upper()}"


def build_google_oauth_flow(client_id: str, client_secret: str, redirect_uri: str, *, state: str | None = None, scopes: list[str] | None = None):
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        build_web_client_config(client_id, client_secret, redirect_uri),
        scopes=scopes or SCOPES,
        state=state,
    )
    flow.redirect_uri = redirect_uri
    return flow


def extract_refresh_token_from_code(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    *,
    state: str,
    authorization_response: str,
    scopes: list[str] | None = None,
) -> str:
    flow = build_google_oauth_flow(client_id, client_secret, redirect_uri, state=state, scopes=scopes)
    flow.fetch_token(authorization_response=authorization_response)
    refresh_token = ((flow.credentials.refresh_token or "").strip())
    if not refresh_token:
        raise RuntimeError("Nessun refresh token ricevuto. Riprova e conferma il consenso.")
    return refresh_token


def verify_channel_identity(creds) -> dict | None:
    return _channel_identity(creds)


def _channel_identity(creds) -> dict | None:
    """Restituisce id e titolo del canale YouTube dell'account autorizzato."""
    from googleapiclient.discovery import build

    service = build("youtube", "v3", credentials=creds, cache_discovery=False)
    response = service.channels().list(part="snippet", mine=True).execute()
    items = response.get("items") or []
    if not items:
        return None
    first = items[0]
    snippet = first.get("snippet") or {}
    return {
        "id": str(first.get("id") or ""),
        "title": str(snippet.get("title") or ""),
    }


def _print_channel_identity(creds) -> dict | None:
    """Mostra il canale autorizzato: serve a non etichettare il token sbagliato."""
    try:
        identity = _channel_identity(creds)
    except Exception as exc:  # rete/API: avvisa ma non blocca la rigenerazione
        print(
            "ATTENZIONE: verifica canale non riuscita "
            f"({type(exc).__name__}). Controlla a mano l'account Google usato."
        )
        return None
    if not identity:
        print("ATTENZIONE: nessun canale YouTube trovato per l'account autorizzato.")
        return None
    print(f"Canale autorizzato: {identity['title']} (id {identity['id']})")
    return identity


def run_oauth_flow(
    client_id: str,
    client_secret: str,
    scopes: list[str] | None = None,
    *,
    verify_channel: bool = False,
) -> str:
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(
        build_client_config(client_id, client_secret),
        scopes=scopes or SCOPES,
    )
    creds = flow.run_local_server(port=0, open_browser=False, prompt="consent")
    refresh_token = (creds.refresh_token or "").strip()
    if not refresh_token:
        raise RuntimeError("Nessun refresh token ricevuto. Riprova e conferma il consenso.")
    if verify_channel:
        _print_channel_identity(creds)
    return refresh_token


def write_token_file(path: str, token: str) -> str:
    """Scrive il refresh token su file con permessi 0600 e restituisce il path."""
    target = os.path.abspath(path)
    directory = os.path.dirname(target) or "."
    os.makedirs(directory, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
    finally:
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rigenera il refresh token OAuth di YouTube.")
    parser.add_argument(
        "--channel",
        default="itphonk",
        choices=["itphonk", "spim"],
        help="Canale target (default: itphonk).",
    )
    parser.add_argument(
        "--out",
        default="",
        help="File di output del token (default: yt_refresh_token_<canale>.txt).",
    )
    args = parser.parse_args(argv)

    channel = args.channel.strip().lower()
    client_id = _get_env_or_prompt("YT_CLIENT_ID", secret=False)
    client_secret = _get_env_or_prompt("YT_CLIENT_SECRET", secret=True)
    if not client_id or not client_secret:
        raise SystemExit("YT_CLIENT_ID e YT_CLIENT_SECRET sono obbligatori.")

    refresh_token = run_oauth_flow(client_id, client_secret, verify_channel=True)

    label = channel.upper()
    out_path = args.out.strip() or f"yt_refresh_token_{channel}.txt"
    written = write_token_file(out_path, refresh_token)
    print(f"=== NUOVO REFRESH TOKEN {label} scritto in {written} (permessi 0600) ===")
    print(f"Copia il contenuto in Vercel come YT_REFRESH_TOKEN_{label} e poi elimina il file.")
    print("Non incollare il token in chat, issue o documenti.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
