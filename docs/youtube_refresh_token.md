# Rigenerare il refresh token YouTube (ItPhonk / spim)

Script: `youtube_auth.py` (usa OAuth Desktop/Installed, scope `youtube.upload`).

## Termux (consigliato)
```bash
pkg install python
pip install google-auth-oauthlib
export YT_CLIENT_ID="..."
export YT_CLIENT_SECRET="..."
python youtube_auth.py --channel itphonk
# opzionale: --channel spim
```

Lo script apre il flusso OAuth (browser/localhost). Se il server locale non è disponibile, stampa un URL da aprire e chiede il codice di autorizzazione.
Al termine stampa **solo** la riga con il nuovo refresh token:

`=== NUOVO REFRESH TOKEN (ItPhonk) ===` (oppure `spim`)

Copia quel valore e aggiornalo nella variabile/secret corrispondente (`YT_REFRESH_TOKEN_ITPHONK` o `YT_REFRESH_TOKEN_SPIM`).

## Nota importante (scadenza ~7 giorni)
Se in Google Cloud la OAuth consent screen è in modalità **Testing**, i refresh token scadono dopo circa 7 giorni.
Per uso stabile imposta la consent screen su **Published** (Publishing status).

## Sicurezza
- Non incollare client secret o refresh token in chat/log pubblici.
- Lo script non stampa il client secret; stampa solo il refresh token finale (necessario per copiarlo).
