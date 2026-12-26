# Sicurezza

## Segnalare una vulnerabilità

Non aprire issue o pull request pubbliche per problemi di sicurezza.

Usa la segnalazione privata di GitHub: scheda **Security** del repository,
poi **Report a vulnerability**. Questa funzione è attiva su
`imerioSp/MusicCreation`.

Nella segnalazione indica:

- il componente o file coinvolto;
- come riprodurre il problema;
- l'impatto atteso;
- se possibile, una correzione proposta.

## Cosa non mettere in issue, PR o chat

- Token OAuth, refresh token, API key, password.
- Indirizzi email personali, numeri di fattura, dati bancari.
- Contenuto dei file di stato runtime.

Se un segreto è stato esposto, revocalo subito dal servizio che lo ha emesso e
sostituiscilo nei Secrets di GitHub/Vercel. Ruotare il segreto è più importante
che rimuoverlo dal testo.

## Versioni supportate

Il progetto è rilasciato sotto licenza [GNU AGPL-3.0](LICENSE). Le correzioni di
sicurezza vengono applicate al ramo `main` e, a partire da `v1.0.0`, ai rilasci
versionati. Usa l'ultima release pubblicata oppure `main` aggiornato.

## Storia del repository e gate anti-PII

Due screenshot (`web/docs/screenshots/frontend-ux-1280.png` e
`web/docs/screenshots/frontend-ux-375.png`) sono stati rimossi dai file correnti,
ma restano nella cronologia git finché non viene eseguita una riscrittura
esplicita. Alcuni commit pubblicati riportano il nome dell'autore.

`scripts/pii_gate.py` controlla i file di testo tracciati, inclusi `tests/` e
`web/`, e segnala indirizzi email che non appartengono a domini di esempio o di
servizio consentiti. I termini riservati (brand, nomi, handle) vengono cercati
solo se `PII_DENYLIST` è impostata. Le immagini non vengono lette: il gate
segnala invece gli screenshot binari sotto `web/docs/screenshots/` e
`docs/screenshots/`, anche se non ancora tracciati.
