import argparse
import getpass
import os
import sys

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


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


def run_oauth_flow(client_id: str, client_secret: str, scopes: list[str] | None = None) -> str:
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(
        build_client_config(client_id, client_secret),
        scopes=scopes or SCOPES,
    )
    creds = flow.run_local_server(port=0, open_browser=False, prompt="consent")
    refresh_token = (creds.refresh_token or "").strip()
    if not refresh_token:
        raise RuntimeError("Nessun refresh token ricevuto. Riprova e conferma il consenso.")
    return refresh_token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rigenera il refresh token OAuth di YouTube.")
    parser.add_argument(
        "--channel",
        default="itphonk",
        choices=["itphonk", "spim"],
        help="Canale target (default: itphonk).",
    )
    args = parser.parse_args(argv)

    channel = args.channel.strip().lower()
    client_id = _get_env_or_prompt("YT_CLIENT_ID", secret=False)
    client_secret = _get_env_or_prompt("YT_CLIENT_SECRET", secret=True)
    if not client_id or not client_secret:
        raise SystemExit("YT_CLIENT_ID e YT_CLIENT_SECRET sono obbligatori.")

    refresh_token = run_oauth_flow(client_id, client_secret)

    label = channel.upper()
    print(f"=== NUOVO REFRESH TOKEN {label} ===")
    # Output intenzionale: l'utente deve copiare il token in Vercel.
    sys.stdout.write(refresh_token + "\n")  # lgtm[py/clear-text-logging-sensitive-data] codeql[py/clear-text-logging-sensitive-data]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


