# MusicCreation

Automazione per il canale/progetto MusicCreation: generazione contenuti, pubblicazione e audit (YouTube, social/Drive, Gmail, Telegram) con workflow GitHub Actions.

## Cosa fa
- Genera idee/brani e asset media (audio/video/cover) e aggiorna lo storico (`history.json`).
- Pubblica/programmazione YouTube e social (Buffer/Drive) con controlli di scheduling.
- Audit catalogo/schedule/commenti e proposte di fix (flusso proposta -> apply).
- Digest/automazioni Gmail e notifiche Telegram.

## Struttura rapida
- `main.py`: entrypoint generazione/pubblicazione.
- `yt_*.py`, `smart_release_launcher.py`, `youtube_spotify_sync.py`: YouTube/scheduling/release.
- `drive_social_*.py`, `social_audit*.py`: social/Drive.
- `gmail_*.py`, `comments_monitor.py`: Gmail e commenti.
- `.github/workflows/`: automazioni CI/cron/apply (azioni pinnate per SHA).
- `scripts/`: utility (es. `git_safe_push.sh`, `merge_state_json.py`).

## Esecuzione locale (sviluppo/test)
```bash
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
python -m pytest -q
```

## Note operative
- I segreti (API key/token) vanno in variabili d'ambiente/Secrets GitHub, mai in chat o nel repo.
- Gli stati runtime sono JSON nel repo: i workflow usano `scripts/git_safe_push.sh` e `scripts/merge_state_json.py` per ridurre conflitti.
- La review PR automatica OpenCode ? disattivata: la review va richiesta all'agente CodeReviewBot (workflow `opencode_review.yml` solo manuale).

## Rigenerare il refresh token YouTube (Termux)

Usa `youtube_auth.py` quando il refresh token OAuth di un canale YouTube scade (es. pubblicazione bloccata).

1. Installa le dipendenze:
   ```bash
   pip install -r requirements.txt
   ```
2. Esporta le credenziali OAuth (Desktop app) senza scriverle nel codice:
   ```bash
   export YT_CLIENT_ID="..."
   export YT_CLIENT_SECRET="..."
   ```
   Se non le esporti, lo script le chiede a prompt.
3. Esegui lo script (default canale `itphonk`, opzionale `spim`):
   ```bash
   python youtube_auth.py --channel itphonk
   ```
   Apri nel browser l'URL mostrato, completa il consenso e torna al terminale. Lo script mostra il canale autorizzato (titolo e id): verifica che sia quello giusto prima di proseguire.
4. Il token non viene stampato a schermo: viene scritto nel file `yt_refresh_token_<canale>.txt` (permessi 0600, oppure il path passato con `--out`). Copia il contenuto in Vercel come variabile `YT_REFRESH_TOKEN_ITPHONK` (per `spim`: `YT_REFRESH_TOKEN_SPIM`) e poi elimina il file. Non condividere il token in chat, issue o documenti.

## Rigenerare il refresh token YouTube da Telegram (flusso web)

Alternativa semi-automatica (consenso Google sempre manuale nel browser):

1. In Telegram (solo admin) invia `/refreshtoken itphonk` oppure `/refreshtoken spim`.
2. Apri il link monouso ricevuto (valido 10 minuti) e completa il consenso Google.
3. La pagina callback mostra il refresh token **una sola volta**: copialo in Vercel come `YT_REFRESH_TOKEN_ITPHONK` o `YT_REFRESH_TOKEN_SPIM`, poi chiudi la pagina.
4. Il token non viene inviato su Telegram, non viene salvato lato server e non va incollato in chat/issue.

Configurazione richiesta (una tantum, senza secret in repo): `YT_OAUTH_STATE_SECRET` su Vercel e redirect URI OAuth `https://music-creation-psi.vercel.app/yt-auth/callback` nel client Google.
