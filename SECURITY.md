# Sicurezza

## Segnalare una vulnerabilità

Non aprire issue o pull request pubbliche per problemi di sicurezza. Usa la
segnalazione privata dalla scheda **Security** del repository GitHub:
"Report a vulnerability" (Private vulnerability reporting).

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

## Storia del repository

La cronologia pubblica del repository è stata controllata e non contiene dati
personali né segreti. Il gate `scripts/pii_gate.py` controlla ogni modifica e
rifiuta email reali e i termini riservati prima che entrino nella storia.
